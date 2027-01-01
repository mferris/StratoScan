#!/usr/bin/env python3
"""The app's side of flight alerts with the app closed (#159).

The person's own radar gets a sealed copy of what they watch, and answers
with sealed alerts. This covers what the app does of it:

- which watches go, and which of their fields (Models/WatchAlertList.swift);
- the keys and the record of opened alerts, and what an alert's push is
  shown as (Shared/WatchAlertInbox.swift, StratoScanNotificationService);
- when a list goes or is taken back, and how what the radar told of is
  taken in (Location/WatchListReporter.swift, Models/WatchTracker.swift);
- the switch, off unless the relay offers it, and the entitlements;
- flights on the radar's screen (#168): shown unless made private, with the
  alerts on or off, by the same list.

The first part reads the source. Where swiftc is installed the second part
compiles the real files for the Mac, with a relay, a keychain and a clock in
memory, and runs them. Nothing here asks a real service, and every flight,
aircraft and radar is made up.

Run: python3 tests/test_app_watch_alerts.py
"""
import pathlib
import platform
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
IOS = ROOT / "ios"
MODELS = IOS / "StratoScan/Models"
SHARED = IOS / "Shared"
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


def before(text, first, then):
    return first in text and then in text and text.index(first) < text.index(then)


inbox = code((SHARED / "WatchAlertInbox.swift").read_text())
builder = code((MODELS / "WatchAlertList.swift").read_text())
reporter = code((IOS / "StratoScan/Location/WatchListReporter.swift").read_text())
glue = code((IOS / "StratoScan/Location/WatchListReporter+App.swift").read_text())
section = code((IOS / "StratoScan/Views/WatchAlertsSection.swift").read_text())
view = code((IOS / "StratoScan/Views/WatchesView.swift").read_text())
settings = code((IOS / "StratoScan/Views/SettingsView.swift").read_text())
search = code((IOS / "StratoScan/Views/FlightSearchView.swift").read_text())
content = code((IOS / "StratoScan/Views/ContentView.swift").read_text())
push = code((IOS / "StratoScan/Pairing/PushManager.swift").read_text())
store = code((IOS / "StratoScan/Pairing/PairingStore.swift").read_text())
client = code((IOS / "StratoScan/Pairing/RelayClient.swift").read_text())
approach = code((IOS / "StratoScan/Location/ApproachReporter.swift").read_text())
app = code((IOS / "StratoScan/App/StratoScanApp.swift").read_text())
service = code((IOS / "StratoScanNotificationService/NotificationService.swift").read_text())
check(re.search(r"if alerts\.saved\.running \{\s*Text\(alerts\.showsSaved \? WatchAlertWords\.keptShown : WatchAlertWords\.kept\)"
                r"\s*if alerts\.changeNotSent \{ Text\(WatchAlertWords\.changeNotSent\) \}\s*\} else if alerts\.saved\.withdrawal != nil \{\s*Text\(WatchAlertWords\.ending\)"
                r"\s*\} else \{\s*Text\(WatchWords\.keptHere\)", view) is not None,
      "\"Kept on this phone only\" is not said while the relay may still have a copy")
identity = code((IOS / "StratoScan/Pairing/RelayIdentity.swift").read_text())

# ---- the keychain groups --------------------------------------------------------------------
GROUP = "$(AppIdentifierPrefix)stratoscan.watch-alert"
own = plistlib.loads((IOS / "StratoScan/App/StratoScan.entitlements").read_bytes())["keychain-access-groups"]
ext = plistlib.loads((IOS / "StratoScanNotificationService/StratoScanNotificationService.entitlements").read_bytes())
check(own == ["$(AppIdentifierPrefix)$(PRODUCT_BUNDLE_IDENTIFIER)", GROUP],
      "the app's own keychain group is first, where its identity goes; the shared one is second")
check(ext == {"keychain-access-groups": [GROUP]}, "the extension has the shared group and nothing else")
check("kSecAttrAccessGroup" not in identity, "the identity names no group, so it is kept in the first")
for target in ("StratoScan/App", "StratoScanNotificationService"):
    check(plistlib.loads((IOS / target / "Info.plist").read_bytes()).get("StratoScanWatchAlertGroup") == GROUP,
          "%s's Info.plist holds the group's name, filled in when built" % target)
yml = (IOS / "project.yml").read_text()
check(yml.count("StratoScanWatchAlertGroup: " + GROUP) == 2 and "keychain-access-groups: [%s]" % GROUP in yml
      and "- $(AppIdentifierPrefix)$(PRODUCT_BUNDLE_IDENTIFIER)\n          - " + GROUP in yml, "project.yml says the same")
proj = (IOS / "StratoScan.xcodeproj/project.pbxproj").read_text()
with_ent = []
for m in re.finditer(r"buildSettings = \{\n(.*?)\n\t\t\t\};", proj, re.S):
    info = re.search(r"INFOPLIST_FILE = (\S+);", m.group(1))
    ent = re.search(r"CODE_SIGN_ENTITLEMENTS = (\S+);", m.group(1))
    with_ent.append((info.group(1).split("/")[0] if info else "", ent.group(1).split("/")[-1] if ent else ""))
check(sorted(with_ent) == sorted(2 * [("", ""), ("StratoScan", "StratoScan.entitlements"), ("StratoScanWidget", "StratoScanWidget.entitlements"),
                                       ("StratoScanNotificationService", "StratoScanNotificationService.entitlements"),
                                       ("StratoScanWatch", ""), ("StratoScanWatchWidget", "")]),
      "each target is signed with its own entitlements, in both configurations: %s" % sorted(set(with_ent)))
for name, times in (("WatchAlertInbox.swift", 3), ("WatchAlertList.swift", 1), ("WatchListReporter.swift", 1),
                    ("WatchListReporter+App.swift", 1), ("WatchAlertsSection.swift", 1)):
    check(proj.count("/* %s in Sources */," % name) == times, "%s is built in %d target%s" % (name, times, "" if times == 1 else "s"))

keychain = body(inbox, "struct WatchAlertKeychain")
# ---- the store --------------------------------------------------------------------------------
check(inbox.count("SecItemAdd(") == 1 and "kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly" in body(keychain, "func add(")
      and "kSecAttrAccessGroup as String: group" in body(keychain, "private func query("),
      "an item is in the shared group by name, readable after the first unlock, on this phone only")
check("case errSecItemNotFound: return .none" in body(keychain, "func read(") and "default: return .unavailable" in body(keychain, "func read("),
      "only \"item not found\" means there is none")
for text, what in ((inbox, "the inbox"), (builder, "the list's builder"), (reporter, "the reporter"), (glue, "its glue"), (section, "the settings")):
    check(not re.search(r"\bprint\(|\bNSLog\b|\bos_log\b|\bLogger\b", text), "%s logs nothing" % what)
check(not re.search(r"\bDate\(\)|URLSession|UserDefaults", inbox + builder) and "URLSession" not in reporter and "UserDefaults" not in reporter,
      "they read no clock of their own, ask no network and keep nothing in the preferences")

# ---- the extension -----------------------------------------------------------------------------
did = body(service, "override func didReceive(")
alert = body(service, "private func watchAlert(")
check(before(did, "WatchAlertPush.isOne(info)", "mutableCopy()") and before(did, "WatchAlertPush.isOne(info)", "AirlineLogos"),
      "a watch alert is taken before anything of the relay's is copied, and before any logo is fetched")
check("UNMutableNotificationContent()" in alert and "request" not in alert and "AirlineLogos" not in alert and "attachments" not in alert
      and before(alert, "content = made(.init())", "WatchAlertPush.shown("),
      "its content is made from nothing, the app's fixed text first, with no logo")
check("Task" not in alert and "URL" not in alert, "and it waits on nothing")

# ---- the switch: nothing shows and nothing goes unless the relay offers it ------------------------
check("var allowed = false" in reporter and "var on = false" in reporter and "var offered: Bool { saved.allowed }" in reporter,
      "off, and not offered, until the relay says otherwise")
check("if alerts.offered || alerts.saved.on || (alerts.saved.unit != nil && ending) || alerts.saved.lost == true { section }" in body(section, "struct WatchAlertsSection"),
      "the settings section shows only then, while it is on or being ended, or to say it went off by itself")
check(".task" not in body(section, "struct WatchAlertsSection") and ".onAppear" not in section and "if !pairing" not in body(settings, ".task(id: WatchAlertsSection.onTheMap(pairing))")
      and re.search(r"\n            \}\s*\.task\(id: WatchAlertsSection\.onTheMap\(pairing\)\) \{\s*if let unit = WatchAlertsSection\.onTheMap\(pairing\) "
                    r"\{ await watchAlerts\.look\(unit: unit\) \}", settings) is not None
      and settings.count("watchAlerts.look(") == 1,
      "the relay is asked from the settings form, which is always there, never from the section that is empty until the answer")
check("alerts.saved.lost == true" in body(section, "private var section") and "Text(WatchAlertWords.lost)" in section and "alerts.lostRead()" in section,
      "and the section says when it went off by itself")
# every line that says "while it is open on screen" gives way once that is not so
for text, line in ((view, "alerts.covering ? WatchAlertWords.empty : WatchWords.empty"),
                   (view, "alerts.covering ? WatchAlertWords.nearAdded : FlightScreens.watchNear"),
                   (search, "WatchListReporter.shared.covering ? WatchAlertWords.nearAdded : FlightScreens.watchNear"),
                   (view, "if alerts.covering { Text(WatchAlertWords.flightHeard) } else { Text(WatchWords.foot) }"),
                   (settings, "if watchAlerts.covering {")):
    check(line in text, "a line about the open app changes with it on: " + line)
everywhere = "".join(code(p.read_text()) for p in sorted((IOS / "StratoScan").rglob("*.swift")))
check(len(re.findall(r'"[^"\n]*open on screen[^"\n]*"', everywhere)) == 4
      and [len(re.findall(r"\b%s\b" % n, everywhere)) for n in ("WatchWords.empty", "WatchWords.foot", "FlightScreens.watchNear")] == [1, 1, 2]
      and len(re.findall(r"(?:if !alerts\.covering \{ |\} else \{ )Text\(WatchWords\.onScreenOnly\)", view)) == everywhere.count("WatchWords.onScreenOnly") == 3,
      "and no screen says it without asking first")
words = body(builder, "enum WatchAlertWords")
check("on screen" not in words, "the words used instead never say it")
check("if alerts.covering," in body(section, "struct WatchClosedSection"), "a watch's own switch shows only while it runs")
check("if let radar = alerts.showsOn {" in body(section, "struct WatchShownSection")
      and "guard let unit = saved.unit, offered || saved.running || saved.withdrawal?.unit == unit else { return nil }" in body(reporter, "var showsOn:") and "offered && saved.pick == true" in body(reporter, "var picking:"), "a flight's \"Show on\" switch shows only where the relay allows it, or may still hold a list")
check(before(app, "watches.becameActive()", "watches.showFlightsOnce(in: .standard)"), "flights from before are shown once the list is read")
check("PairingStore.main(of: PairingStore.savedRadars())" in glue and "PairingStore.main(of: pairing.radars)" in section,
      "the radar flights are shown on is the one Settings offers")
check("if alerts.picking {\n                WatchRadarPick()" in body(section, "struct WatchAlertsSection")
      and "if alerts.picking(for: [watch]) {\n                    WatchRadarPick()" in body(section, "struct WatchShownSection")
      and "if alerts.picking(for: list.watches) { Section { WatchRadarPick() } }" in view
      and "alerts.saved.pick == true ? nil" in section and "unit == nil ||" in body(section, "private var section"),
      "the main radar unpaired: Settings, the list and the flight's page ask for another, and none is picked for the person")
check("watch" not in body(push, "enum Kind: String").lower(), "it is not one of the relay's readable alert kinds")
check("WatchListReporter.shared.choicesChanged()" in body(push, "private func effectiveChanged()"),
      "the master switch and iOS's permission reach it")
check("PushManager.shared.alertsOn && PushManager.shared.permission != .denied" in glue, "and it runs only while both allow")
for f in ("func setShareLocation(", "func pair(_ link", "func adopt(", "func unpair(_ radar: Radar)", "func refresh()"):
    check("WatchListReporter.shared.choicesChanged()" in body(store, f), "%s tells it" % f.split("(")[0][5:])
check("WatchListReporter.shared.woken()" in body(approach, "private func report("), "a wake for the location tries what is owed")
launch = body(push, "didFinishLaunchingWithOptions")
check("WatchListReporter.shared.begin()" in launch and before(launch, "await PushManager.shared.refreshPermission()", "WatchListReporter.shared.woken()"),
      "at launch it is woken once iOS has said whether notifications are allowed")
check(before(app, "await PushManager.shared.refreshPermission()", "await WatchListReporter.shared.cameForward()")
      and "WatchListReporter.shared.wentToBackground()" in app and ".onReceive(watches.changed) { WatchListReporter.shared.listChanged($0) }" in app,
      "the app tells it when it comes forward, leaves, and the list changes")
check("ApproachReporter.shared.vet(" in glue and "ApproachReporter.shared.boxKey(for: $0)" in glue
      and before(body(reporter, "private func attempt()"), "await world.vetted(unit)", "WatchAlertBox.seal("),
      "a list is sealed only to a radar this phone paired itself, its key checked")
check("WatchFile.corruptName" in glue, "a file set aside is not taken for an emptied list")

# ---- what was saved before a radar became the main one is asked about once ----------------------------
asks = body(section, "struct ShowSavedQuestion")
due = body(asks, "private var due:")
check(".alert(" in asks and ".confirmationDialog(" not in asks and asks.count("alerts.answer(show: true, for: q.unit)") == asks.count("alerts.answer(show: false, for: q.unit)") == 1
      and "Button(WatchAlertWords.showYes) { alerts.answer(show: true" in asks and "Button(WatchAlertWords.showNo) { alerts.answer(show: false" in asks,
      "asked in the system's own alert, for one radar by its id: no tap beside it answers it")
check(all(x in due for x in ("clear", "!pairing.busy", "pairing.pendingLink == nil", "setup.pendingLink == nil", "setup.unprotectedLink == nil", "!setup.active", "return alerts.question")),
      "never over the pairing question, a pairing under way or a radar being set up")
up = body(content, "private var nothingUp: Bool")
check("ShowSavedQuestion(clear: nothingUp && pairing.message == nil)" in content and all(re.search(r"\b%s\b" % x, up) for x in re.findall(r"isPresented: \$(show\w+)", content) + ["showWatches", "showWelcome", "detailsInSheet"])
      and "ShowSavedQuestion(clear: !scanning)" in settings and "ShowSavedQuestion(clear: asking == nil)" in view,
      "on the map with nothing else up, in Settings and over the list")
check('"Show your saved flights and aircraft on ' in builder and 'showYes = "Show them"' in builder and 'showNo = "Keep them private"' in builder, "in these words")
for where, name in ((body(content, "private var pairingMessage"), "the pairing question"), (body(content, "private var setupMessage"), "the setup question")):
    check("if WatchListReporter.shared.wouldBeMain { text +=" in where and "WatchAlertWords.canShow }" in where, "%s says that what is saved can show there, when this radar becomes the main one" % name)
for f in ("func pair(_ link", "func adopt("):
    b = body(store, f)
    check(before(b, "let first = WatchListReporter.shared.wouldBeMain", "radars.append(") and "WatchAlertWords.canShow" in b, "%s says so too, going by what was so before it" % f.split("(")[0])
check('"To share flights and aircraft with this radar, scan its pairing code again."' in builder, "a radar to be scanned again says what for")

# ---- the pairing codes' keys, and a radar the relay no longer lists -----------------------------------
keys = body(identity, "enum PairKey")
every = body(keys, "static func forgetAll()")
check("SecItemDelete(" in every and "kSecAttrService as String: service" in every and "kSecAttrAccount" not in every and "stratoscan.pair.key" in keys, "every key from a pairing code can go at once, and only those")
left = body(store, "func forgetOldKeys()")
check(before(left, "guard radars.isEmpty, Self.savedUnits().isEmpty, UIApplication.shared.isProtectedDataAvailable else { return }", "PairKey.forgetAll()")
      and store.count("PairKey.forgetAll()") == 1 and app.count("pairing.forgetOldKeys()") == 1
      and before(app[app.index("Endpoint.shared.finder"):], "UIApplication.didBecomeActiveNotification", "pairing.forgetOldKeys()"),
      "with no radar saved those an earlier installation left go, never while the phone is locked and the radars can't be read")
check(before(body(store, "func unpair(stranger"), "relay.unpair(unit: unit)", "PairKey.keep(nil, for: unit)"), "and that of a radar this phone never paired with, once unpaired")
check("!listed.contains(unit) ? .gone" in glue and "unlisted: { await PairingStore.current?.refresh() }" in glue and glue.count(".refresh()") == 1
      and "Self.current = self" in body(store, "init()"), "a main radar the relay no longer lists has the paired radars read again, and nothing else does")

# ---- one moment, shown once --------------------------------------------------------------------------
host = body(view, "struct WatchesHost")
check(before(host, "tracker.attach(list: list, model: viewModel)", "WatchListReporter.shared.attach(tracker)")
      and before(host, "WatchListReporter.shared.attach(tracker)", "tapped(PushManager.shared.openWatch)"),
      "what the radar told of is taken in as the tracker gets its list, and a tap waits for it")
present = body(push, "willPresent notification")
check("!WatchListReporter.shared.arrived(info) { return [] }" in present and "[.banner, .sound, .list]" in present,
      "a push the app tells of itself shows no banner of iOS's; any other shows as before")
check("tracker.open(id)" in body(host, "private func tapped(") and "tracker.pageAsked = id" in body(host, "private func tapped(")
      and "showing = true" in body(host, "private func tapped("), "a tap opens it on the map, else its page, else the list")
check("PushManager.shared.$openWatch" in content, "and closes whatever else is open")
check("guard let model, !held else { return }" in (MODELS / "WatchTracker.swift").read_text(), "no tick runs while the tracker is held")

# ---- what is sent to the relay ----------------------------------------------------------------------------
check('"/v1/phone/watches"' in body(client, "func watches(") and "blob ?? NSNull()" in body(client, "func watches(")
      and '"/v1/phone/watches/status"' in body(client, "func watchStatus(") and 'reason: said?["reason"] as? String' in client,
      "the relay's two routes, as relay/README.md has them")

# ---- the compiled checks ---------------------------------------------------------------------------------------
swiftc = shutil.which("swiftc") or (subprocess.run(["xcrun", "--find", "swiftc"], capture_output=True, text=True).stdout.strip()
                                    if shutil.which("xcrun") else "")
if not swiftc or platform.system() != "Darwin":
    print("skip the compiled checks: no swiftc here (they run on the Mac that builds the app)")
    print("\n%d FAILED" % fails if fails else "\nall passed")
    sys.exit(1 if fails else 0)

# the tracker's stand-ins for the rest of the app are its own test's
FAKES = re.search(r"FAKES = r'''(.*?)'''", (ROOT / "tests/test_app_watch_tracker.py").read_text(), re.S).group(1)

MAIN = r'''import Combine
import CryptoKit
import Foundation

let work = URL(fileURLWithPath: CommandLine.arguments[2])
var failed = 0
func check(_ ok: Bool, _ what: String) {
    print((ok ? "ok   " : "FAIL ") + what)
    if !ok { failed += 1 }
}

/// One clock: seconds that pass only when the test says so.
@MainActor enum Clock {
    static var t: Int { Int(f) }
    static var f = 0.0
}
let START = 1_768_003_200 + 20_280 + 43_200
/// Let everything that can run, run.
@MainActor func rest() async { for _ in 0..<400 { await Task.yield() } }
@MainActor func pass(_ s: Double) async {
    await rest()
    var left = s
    while left > 0 { Clock.f += min(left, 1); left -= 1; if s < 100 { await rest() } }
    await rest()
}

final class Memory: WatchAlertStore {
    var items: [String: [String: Data]] = [:]
    var locked = false
    func read(_ service: String, _ account: String) -> WatchAlertStored {
        if locked { return .unavailable }
        return items[service]?[account].map { .item($0) } ?? .none
    }
    func add(_ service: String, _ account: String, _ data: Data) -> WatchAlertAdded {
        if locked { return .unavailable }
        if items[service]?[account] != nil { return .exists }
        items[service, default: [:]][account] = data
        return .added
    }
    func set(_ service: String, _ account: String, _ data: Data) -> Bool {
        if locked { return false }
        items[service, default: [:]][account] = data
        return true
    }
    func remove(_ service: String, _ account: String) -> Bool {
        if locked { return false }
        items[service]?[account] = nil
        return true
    }
    func all(_ service: String) -> [String: Data]? { locked ? nil : items[service] ?? [:] }
}

let O = [33.5, -84.5], D = [35.8776, -78.7875]
let radarID = Curve25519.Signing.PrivateKey()
let UNIT = radarID.publicKey.rawRepresentation.base64urlString
let UNIT2 = Curve25519.Signing.PrivateKey().publicKey.rawRepresentation.base64urlString
let phoneKey = Curve25519.Signing.PrivateKey()
let PHONE = phoneKey.publicKey.rawRepresentation.base64urlString

/// What the radar does with a list: the seal, then the phone's signature.
func openList(_ blob: String, unit: String, box: Curve25519.KeyAgreement.PrivateKey) -> [String: Any]? {
    let raw = [UInt8](Data(base64url: blob)!)
    let eph = Data(raw[1..<33])
    guard let shared = try? box.sharedSecretFromKeyAgreement(with: .init(rawRepresentation: eph)),
          let sealed = try? ChaChaPoly.SealedBox(combined: Data(raw[33...])) else { return nil }
    let key = shared.hkdfDerivedSymmetricKey(using: SHA256.self, salt: Data(), sharedInfo: WatchAlertBox.listInfo + eph + box.publicKey.rawRepresentation, outputByteCount: 32)
    guard let inner = try? ChaChaPoly.open(sealed, using: key, authenticating: Data((PHONE + "\n" + unit).utf8)) else { return nil }
    let sig = Data(inner.prefix(64)), plain = Data(inner.dropFirst(64))
    guard phoneKey.publicKey.isValidSignature(sig, for: WatchAlertBox.signedText(unit: unit, phone: PHONE, plain: plain)) else { return nil }
    return try? JSONSerialization.jsonObject(with: plain) as? [String: Any]
}

/// An alert as a radar seals it.
func alertBlob(_ fields: [String: Any], key: String, unit: String = UNIT, pub: String, auth: String, at: Int, sent: Int) -> String {
    var d = fields
    d["v"] = 1; d["at"] = at; d["sent"] = sent
    var json = try! JSONSerialization.data(withJSONObject: d, options: [.sortedKeys])
    json += Data(repeating: 0x20, count: WatchAlertBox.alertSize - json.count)
    return try! WatchAlertBox.seal(json, to: .init(rawRepresentation: Data(base64url: pub)!), salt: Data(base64url: auth)!,
                                   info: WatchAlertBox.alertInfo, about: unit + "\n" + key)
}

@MainActor
final class World {
    let dir: URL
    let memory: Memory
    let list: WatchList
    let model = RadarViewModel()
    var tracker: WatchTracker
    var reporter: WatchListReporter!
    var bag: Set<AnyCancellable> = []

    // the rest of the app, and the relay
    var paired: Set<String>? = [UNIT, UNIT2]
    var may = true
    var shares = false
    var vetted: WatchListReporter.Listing? = .yes
    var vettings = 0
    let box = Curve25519.KeyAgreement.PrivateKey()
    var answers: [WatchListReporter.Answer] = []
    var puts: [(unit: String, blob: String)?] = []
    var putTimes: [Int] = []
    var rev = 1
    var held = WatchListReporter.Held(status: 200, allowed: true)
    var asks: [[String]] = []
    var shownAsks: [Int?] = []
    var relayGone = false
    var code: Data?
    var delivered: [String] = []
    /// The radar the map reads; nothing, as when none is paired.
    var main: String?
    /// Runs while a list is on its way.
    var during: (() -> Void)?
    /// What the person says when asked whether what they saved may show; nothing, when they are yet to.
    var says: Bool? = true
    var unlisted = 0
    var onUnlisted: (() -> Void)?

    init(_ name: String, again from: World? = nil, attach: Bool = true) {
        dir = from?.dir ?? work.appendingPathComponent(name, isDirectory: true)
        memory = from?.memory ?? Memory()
        list = WatchList(file: WatchFile(directory: dir), now: Clock.t)
        tracker = World.tracker(dir)
        if let from { inherited = from.sealTo; held = from.held; rev = from.rev; paired = from.paired }
        reporter = make()
        list.changed.sink { [weak self] by in MainActor.assumeIsolated { self?.reporter.listChanged(by) } }.store(in: &bag)
        reporter.objectWillChange.sink { [weak self] in
            Task { @MainActor in if let self, let says = self.says, let q = self.reporter.question { self.reporter.answer(show: says, for: q.unit) } }
        }.store(in: &bag)
        if attach { self.attach() }
    }
    static func tracker(_ dir: URL) -> WatchTracker {
        let d = UserDefaults(suiteName: "stratoscan-watch-alerts-test-none")!
        return WatchTracker(directory: dir, defaults: d, clock: { MainActor.assumeIsolated { Clock.t } })
    }
    func attach() { tracker.attach(list: list, model: model); reporter.attach(tracker) }

    func make() -> WatchListReporter {
        WatchListReporter(directory: dir, world: .init(
            now: { Clock.t },
            identity: { phoneKey },
            paired: { [unowned self] in paired },
            mayAlert: { [unowned self] in may },
            sharesLocation: { [unowned self] _ in shares },
            vetted: { [unowned self] _ in await Task.yield(); vettings += 1; return vetted },
            boxKey: { [unowned self] _ in box.publicKey },
            put: { [unowned self] what in
                await Task.yield()
                puts.append(what)
                putTimes.append(Clock.t)
                let run = during
                during = nil
                run?()
                await Task.yield()
                if !answers.isEmpty {
                    let a = answers.removeFirst()
                    if a.status != 200 { return a }
                }
                guard what != nil else { held.have = false; held.rev = nil; return .init(status: 200) }
                rev += 1
                held.have = true; held.rev = rev; held.unit = what?.unit; held.collected = nil
                return .init(status: 200, rev: rev)
            },
            held: { [unowned self] _, ack, shown in
                asks.append(ack)
                shownAsks.append(shown)
                await Task.yield()
                if relayGone { return .init() }
                held.missed.removeAll { ack.contains($0.key) }
                var out = held
                if let had = shown, let s = held.shown, s.rev <= had { out.shown = nil }
                if shown == nil { out.shown = nil }
                return out
            },
            watches: { [unowned self] in WatchFile(directory: dir).load() },
            store: memory,
            sleep: { s in
                let until = Clock.f + s
                while Clock.f < until, !Task.isCancelled { await Task.yield() }
            },
            random: { _ in 7 },
            delivered: { [unowned self] in delivered },
            mainRadar: { [unowned self] in main },
            radarName: { $0 == UNIT ? "Example" : nil },
            pairKey: { [unowned self] in $0 == UNIT ? code : nil },
            unlisted: { [unowned self] in unlisted += 1; onUnlisted?() }))
    }

    @discardableResult
    func flight(_ callsign: String = "XXX123", number: String = "XX123", moments: [Watch.Moment] = [.tookOff, .approach, .landed],
                note: String? = nil, show: Bool = false) -> UUID {
        var m = Watch.Matched(origin: "QQA", destination: "RDU")
        m.originPos = O
        m.destinationPos = D
        let made = list.add(target: .init(kind: .flight, number: number, date: "2026-01-10", callsign: callsign), role: .meeting,
                            place: .init(kind: .me), moments: moments, note: note, dbFlags: nil, rarePrivate: nil, category: nil,
                            matched: m, showOnRadar: show, groups: .shared, now: Clock.t)
        guard case .added(let w) = made else { fatalError("not added") }
        return w.id
    }
    func saved(_ id: UUID) -> Watch? { list.watches.first { $0.id == id } }
    var lists: [[String: Any]] { puts.compactMap { $0 }.map { openList($0.blob, unit: $0.unit, box: box) ?? [:] } }
    var last: [String: Any] { lists.last ?? [:] }
    var lastWatches: [[String: Any]] { last["watches"] as? [[String: Any]] ?? [] }
    /// Who the newest list says to seal to; for an app started again, an earlier run's.
    var inherited: [String: String] = [:]
    var sealTo: [String: String] { last["alert"] as? [String: String] ?? inherited }
    /// The radar's answer to the newest list: an alert for one watch.
    func alert(_ id: UUID, _ moment: Watch.Moment, at: Int, sent: Int? = nil, hex: String = "a00001", more: [String: Any] = [:],
               secret: Data? = nil) -> (key: String, blob: String) {
        let to = sealTo
        let w = saved(id)
        let key = WatchMatch.momentKey(secret: secret ?? w!.secret, moment: moment, hex: hex, at: at, hmac: WatchTracker.hmac)
        var d: [String: Any] = ["id": id.uuidString, "kind": moment == .near ? "aircraft" : "flight", "moment": moment.rawValue,
                                "name": moment == .near ? "N12345" : "XX123", "hex": hex]
        if moment == .near { d["place"] = "radar" }
        if moment == .landed { d["certain"] = false; d["timeEstimated"] = true }
        d.merge(more) { $1 }
        return (key, alertBlob(d, key: key, pub: to["pub"]!, auth: to["auth"]!, at: at, sent: sent ?? at))
    }
    func testAlert() -> (key: String, blob: String) {
        let to = last["alert"] as! [String: String], key = (last["test"] as! [String: Any])["key"] as! String
        return (key, alertBlob(["moment": "test"], key: key, pub: to["pub"]!, auth: to["auth"]!, at: Clock.t, sent: Clock.t))
    }
    func inbox() -> WatchAlertInbox { .init(store: memory) }
    /// What the extension does with a push.
    func push(_ a: (key: String, blob: String)) -> WatchAlertPush.Shown {
        WatchAlertPush.shown(["kind": "watch", "key": a.key, "blob": a.blob, "title": "Invented", "body": "Invented by the relay"],
                             now: Clock.t, inbox: inbox(), locale: Locale(identifier: "en_US"), timeZone: TimeZone(identifier: "UTC")!)
    }
    func ready() async {
        await reporter.look(unit: UNIT)
        reporter.turn(on: true, unit: UNIT)
        await rest()
    }
    /// The relay no longer allows this phone: its list isn't kept once alerts are off.
    func refuse() async {
        held.allowed = false
        await reporter.look(unit: nil)
        held.allowed = true
    }
}

// ---- which watches go, and what of them ------------------------------------------------------

func keysIn(_ any: Any) -> Set<String> {
    if let d = any as? [String: Any] { return d.reduce(into: Set(d.keys)) { $0.formUnion(keysIn($1.value)) } }
    if let a = any as? [Any] { return a.reduce(into: []) { $0.formUnion(keysIn($1)) } }
    return []
}
func object(_ e: WatchAlertBox.List.Entry) -> [String: Any] {
    try! JSONSerialization.jsonObject(with: JSONEncoder().encode(e)) as! [String: Any]
}

@MainActor func choosing() {
    let now = Clock.t
    func made(_ target: Watch.Target, _ moments: [Watch.Moment], place: Watch.Place = .init(kind: .radar)) -> Watch {
        WatchRules.make(target: target, role: target.kind == .flight ? .meeting : nil, place: place, moments: moments, note: "Aunt Example",
                        now: now, secret: WatchList.randomBytes)!
    }
    var f = made(.init(kind: .flight, number: "XX123", date: "2026-01-10", callsign: "XXX123"), [.tookOff, .approach, .landed],
                 place: .init(kind: .saved, name: "Home Example", lat: 1.25, lon: 2.5))
    var m = Watch.Matched(origin: "QQA", destination: "RDU")
    m.originPos = O; m.destinationPos = D
    m.last = Watch.Heard(lat: 34, lon: -83, altFt: 30_000, ground: false, gs: 400, track: 60, vrate: 0, callsign: "XXX123", at: now - 60, antenna: true)
    m.hex = "a00001"; m.state = .airborne; m.lastSeenAt = now - 60
    m.fired = [.init(moment: .tookOff, at: now - 600)]
    f.matched = m
    f.scheduleAlerts = true
    f.lookup = Watch.Lookup(at: now, result: "none")
    f.fromSearch = true
    func why(_ w: Watch, shares: Bool = false) -> WatchAlertList.Out? { WatchAlertList.why(w, sharesLocation: shares, now: now) }
    check(why(f) == nil, "a flight with a callsign and a destination goes")

    check(WatchAlertList.entry(f).schedule == nil, "with no airline times when the phone has none")
    f.schedule = Watch.Schedule(fetchedAt: now - 100, number: "XX 123", callsign: "XXX123", airline: "Example Air", status: "scheduled",
                                from: .init(code: "QQA", sched: now - 900, revised: now - 600, gate: "B7"),
                                to: .init(code: "RDU", sched: now + 5_000), model: "Example 320")
    let sent = object(WatchAlertList.entry(f))
    let text = String(decoding: try! JSONSerialization.data(withJSONObject: sent), as: UTF8.self)
    check(Set(sent.keys) == ["id", "created", "expires", "target", "moments", "secret", "matched", "schedule"], "with these fields and no other: \(sent.keys.sorted())")
    check(keysIn(sent).isDisjoint(with: ["note", "status", "gate", "revised", "fetchedAt", "airline", "model", "scheduleAlerts", "lookup", "role", "place", "name", "showOnRadar", "fromSearch", "alertsClosed", "unit"])
          && !text.contains("Example") && !text.contains("1.25"), "not the note, the rest of the schedule, the role, a saved place or its name")
    check((sent["schedule"] as! NSDictionary) == ["from": ["sched": now - 600], "to": ["sched": now + 5_000], "until": now - 100 + 6 * 86_400],
          "the airline's times as the rules read them, and gone six days after the relay got them")
    var again = f; again.schedule!.fetchedAt = now
    check(WatchAlertList.mark(WatchAlertList.entry(again)) == WatchAlertList.mark(WatchAlertList.entry(f)), "the same times looked up again are no new list")
    var far = f; far.schedule!.fetchedAt = now - 6 * 86_400 + 5_000 + WatchMatch.departLateS - 1
    check(WatchAlertList.mark(WatchAlertList.entry(far)) != WatchAlertList.mark(WatchAlertList.entry(f)), "unless the radar had to drop the last copy before the flight was over")
    far.schedule!.fetchedAt += 1
    check(WatchAlertList.mark(WatchAlertList.entry(far)) == WatchAlertList.mark(WatchAlertList.entry(f)), "to the second")
    again.schedule!.to.revised = now + 6_000
    check(WatchAlertList.mark(WatchAlertList.entry(again)) != WatchAlertList.mark(WatchAlertList.entry(f)), "a delay is")
    again.schedule!.to.revised = now - 9_000
    check(WatchAlertList.entry(again).schedule == nil, "an arrival before its departure is not sent: a radar can use neither")

    var w = f; w.alertsClosed = false
    check(why(w) == .off, "one switched off stays")
    w = f; w.target.callsign = nil
    check(why(w) == .noRoute, "nor one with no callsign")
    w = f; w.matched?.destinationPos = nil
    check(why(w) == .noRoute, "or no destination")
    w = f; w.moments = []
    check(why(w) == .noMoments, "or nothing asked for")
    w = f; w.matched?.fired?.append(.init(moment: .landed, at: now, certain: false))
    check(why(w) == .over, "a flight that has landed, or probably, is out")
    w = f; w.moments = [.tookOff]
    check(why(w) == .over, "as is one that has told all it was asked for: its position isn't sent any more")
    w = f; w.schedule = nil; w.matched?.over = true
    check(why(w) == .over, "and one that is over")

    var a = made(.init(kind: .aircraft, hex: "a00002", reg: "N12345"), [.near], place: .init(kind: .radar, nm: 9_999))
    check(why(a) == nil && object(WatchAlertList.entry(a))["place"] as? [String: Double?] == nil
          && (object(WatchAlertList.entry(a))["place"] as? [String: Any])?["nm"] as? Double == 50, "an aircraft near the radar goes, at most 50 nm")
    a.place = .init(kind: .me, nm: 3)
    check(why(a) == .noLocation && why(a, shares: true) == nil, "near me only while that radar is told where the phone is")
    check((object(WatchAlertList.entry(a))["place"] as? [String: Any])?.keys.sorted() == ["kind"], "and how near is not said")
    a.target.hex = nil
    check(why(a, shares: true) == .notIdentified, "one with no address waits")
    for t in [Watch.Target(kind: .type, typeCode: "A388"), .init(kind: .group, group: "display_teams")] {
        check(why(made(t, [.near])) == .notOffered, "a \(t.kind.rawValue) does not go")
    }

    // a field no radar would read costs the whole list there: it is left out
    var odd = f
    odd.target.number = String(repeating: "X", count: 40)
    odd.matched?.reg = "\u{e9}"
    odd.matched?.last?.gs = -5
    odd.matched?.last?.altFt = .infinity
    odd.matched?.rejected = ["A00009", "nonsense"] + (0..<40).map { String(format: "a0%04x", $0) }
    let o = object(WatchAlertList.entry(odd))
    let om = o["matched"] as! [String: Any], ol = om["last"] as! [String: Any]
    check((o["target"] as! [String: Any])["number"] == nil && om["reg"] == nil && ol["gs"] == nil && ol["altFt"] == nil
          && (om["rejected"] as! [String]).count == 20, "fields a radar would refuse are left out")

    var later = f
    later.matched?.last?.lat = 34.5; later.matched?.last?.at = now; later.matched?.lastSeenAt = now
    func mark(_ w: Watch) -> String { WatchAlertList.mark(WatchAlertList.entry(w)) }
    check(mark(later) == mark(f), "a new position is no change")
    later.matched?.state = .approach
    check(mark(later) != mark(f), "a new state is")

    var many: [Watch] = [a]
    for i in 0..<25 { var x = f; x.id = UUID(); x.created = now - i; many.append(x) }
    a.target.hex = "a00002"; a.place = .init(kind: .radar); many[0] = a
    let all = WatchAlertList.make(many, sharesLocation: false, now: now)
    check(all.entries.count == 20 && all.entries.allSatisfy { $0.target.kind == "flight" } && all.out.values.filter { $0 == .tooMany }.count == 6,
          "twenty at most, flights first, the rest known as not covered")
}

// ---- keys, records and what a push shows ---------------------------------------------------------

@MainActor func opening() async {
    let w = World("opening")
    let id = w.flight()
    await w.ready()
    await w.refuse()
    let fixed = WatchAlertPush.Shown()
    check(fixed.title == "StratoScan" && fixed.body == "A flight or aircraft has news", "the app's fixed text")
    let took = w.alert(id, .tookOff, at: Clock.t)
    let real = w.push(took)
    check(real.body.hasPrefix("XX123 took off at") && !real.silent && real.watch == id.uuidString && real.moment == "took_off" && real.at == Clock.t,
          "an alert that opens has its real words, and the watch it is about: \(real.body)")
    check(Set(real.info.keys) == ["kind", "key", "watch", "moment", "at"], "and nothing else of the push is kept")
    let again = w.push(took)
    check(again.body == real.body && again.silent, "sent again at once (Apple's answer was lost), it says the same, with no second sound")
    await pass(700)
    let late = w.push(took)
    check(late.body == fixed.body && late.silent && late.watch == nil, "repeated later, the fixed text")

    func refused(_ blob: String, _ key: String, _ what: String) {
        let s = w.push((key, blob))
        check(s.body == fixed.body && s.title == fixed.title && s.watch == nil && w.inbox().record(key) == nil, what + ": the fixed text, and no record")
    }
    let old = w.alert(id, .approach, at: Clock.t - 21_700)
    refused(old.blob, old.key, "over six hours old")
    let ahead = w.alert(id, .approach, at: Clock.t, sent: Clock.t + 400)
    refused(ahead.blob, ahead.key, "from more than five minutes ahead")
    let good = w.alert(id, .landed, at: Clock.t)
    refused(good.blob, "AAAAAAAAAAAAAAAAAAAAAA", "with another's key")
    refused(String(good.blob.dropLast(2)) + (good.blob.hasSuffix("AA") ? "BB" : "AA"), good.key, "changed on the way")
    refused("nonsense", good.key, "nonsense")
    let none = WatchAlertPush.shown(["kind": "watch", "title": "Invented"], now: Clock.t, inbox: w.inbox())
    check(none == fixed, "with nothing in it, the fixed text")
    w.memory.locked = true
    check(w.push(good).body == fixed.body, "before the first unlock, the fixed text")
    w.memory.locked = false
    check(w.push(good).body.contains("probably landed"), "and the same alert opens once it is unlocked")

    // the pair before is good for a day
    let kept = w.last
    let before = w.alert(id, .heard, at: Clock.t)
    w.reporter.turn(on: false, unit: nil); w.reporter.turn(on: true, unit: UNIT)
    await pass(10)
    check((w.last["alert"] as! [String: String]) != (kept["alert"] as! [String: String]), "off and on again makes a new key")
    check(w.push(before).watch != nil, "an alert already on its way still opens with the one before")
    let keys = WatchAlertKeys(store: w.memory)
    check(keys.forOpening(now: Clock.t + 86_500)?.count == 1, "for a day")
    keys.forgetOld(now: Clock.t + 86_500)
    check(w.memory.items[WatchAlertKeys.service]?.keys.sorted() == ["current"], "and is then deleted")

    // how long a record is kept
    var box = w.inbox()
    let n = w.memory.items[WatchAlertInbox.service]!.count
    box.prune(now: Clock.t + 90_000)
    check(w.memory.items[WatchAlertInbox.service]!.count == n, "a record the app hasn't used is kept past a day")
    for r in box.records()! { box.change(r.key) { $0.applied = true } }
    box.prune(now: Clock.t + 80_000)
    check(!w.memory.items[WatchAlertInbox.service]!.isEmpty, "one it has used, for about a day")
    box.prune(now: Clock.t + 90_000)
    check(w.memory.items[WatchAlertInbox.service]!.isEmpty, "and then goes")
    _ = w.push(w.alert(id, .tookOff, at: Clock.t))
    box.prune(now: Clock.t + 604_801)
    check(w.memory.items[WatchAlertInbox.service]!.isEmpty, "none is kept past seven days")
    box = w.inbox()
}

// ---- when a list goes -----------------------------------------------------------------------------------

@MainActor func off() async {
    let w = World("off")
    w.held = .init(status: 404)
    w.flight()
    w.reporter.woken()
    await w.reporter.look(unit: UNIT)
    await w.reporter.cameForward()
    await w.reporter.leftScreen()
    await pass(30)
    check(!w.reporter.offered && !w.reporter.covering && w.puts.isEmpty, "the relay's switch off: nothing offered, nothing sent")
    check(!FileManager.default.fileExists(atPath: w.dir.appendingPathComponent("alerts.json").path) && w.memory.items.isEmpty,
          "and nothing kept: no state, no key")
    check(!w.tracker.held, "and the tracker is never held")
    w.held = .init(status: 200, allowed: false)
    await w.reporter.look(unit: UNIT)
    check(!w.reporter.offered, "nor is it offered to a phone the relay doesn't allow")
    w.held.allowed = true
    await w.reporter.look(unit: UNIT)
    check(w.reporter.offered && w.puts.isEmpty && !w.reporter.saved.on, "allowed, it is offered, and still off")
}

@MainActor func sending() async {
    let w = World("sending")
    let id = w.flight(note: "Aunt Example")
    w.answers = [.init(status: 0), .init(status: 503)]
    await w.ready()
    check(w.puts.count == 1 && w.reporter.saved.listOwed && w.reporter.trying, "turned on, a list goes; one that did not arrive is still owed")
    check(w.reporter.line(w.saved(id)!) == "Not sent yet", "and the flight says so")
    await pass(6)
    check(w.puts.count == 2 && w.reporter.saved.listOwed, "tried again after 5 s")
    await pass(16)
    check(w.puts.count == 3 && !w.reporter.saved.listOwed, "and 15 s later, until it is taken")
    let ats = w.lists.map { $0["at"] as! Int }
    check(ats == ats.sorted() && Set(ats).count == 3 && Set(w.puts.map { $0!.blob }).count == 3, "each is signed and sealed anew, always later")
    check(w.puts.allSatisfy { $0!.unit == UNIT } && (w.last["until"] as! Int) == ats.last! + 604_800, "for the chosen radar, for seven days")
    check(w.lastWatches.count == 1 && (w.last["test"] as? [String: Any])?["key"] as? String == w.reporter.saved.test?.key,
          "with the flight and the test that was asked for")
    let onDisk = try! String(contentsOf: w.dir.appendingPathComponent("alerts.json"), encoding: .utf8)
    check(!onDisk.contains("XX12") && !onDisk.contains("a0000") && !onDisk.contains("Example"), "what is kept of it names no flight")
    check(w.reporter.line(w.saved(id)!) == "Waiting for your radar" && w.reporter.testState == .waiting, "waiting for the radar")
    w.held.collected = Clock.t
    await w.reporter.look(unit: nil)
    check(w.reporter.line(w.saved(id)!) == "Waiting for your radar", "collected alone proves nothing")
    let test = w.testAlert()
    check(w.push(test).body.hasPrefix("Test alert from your radar"), "the test alert comes")
    check(w.reporter.arrived(["kind": "watch", "key": test.key]), "with the app open it is shown as it is")
    check(w.reporter.testState == .worked && w.reporter.line(w.saved(id)!) == "Sent to your radar", "the test worked, and the flight was sent")
    check(w.reporter.lasts?.hasPrefix("Lasts until ") == true, "until when is said")

    // the person changes something: two seconds later
    await pass(20)
    let count = w.puts.count
    w.flight("XXX124", number: "XX124")
    await rest()
    check(w.puts.count == count, "a flight added waits a moment")
    await pass(3)
    check(w.puts.count == count + 1 && w.lastWatches.count == 2, "and goes 2 s later")
    check(w.last["test"] == nil, "a test that worked is not asked again")
    var off = w.saved(id)!
    off.alertsClosed = false
    check(w.tracker.edited(off), "its own switch is turned off")
    await pass(10)
    check(w.puts.count == count + 2 && w.lastWatches.count == 1, "and it leaves the list")
    check(zip(w.putTimes, w.putTimes.dropFirst()).allSatisfy { $1 - $0 >= 5 }, "never two lists within 5 s")

    // what changes by itself waits for the app to leave the screen
    let other = w.list.watches.first { $0.id != id }!
    var moved = other
    moved.matched?.hex = "a00001"
    moved.matched?.state = .airborne
    moved.matched?.last = Watch.Heard(lat: 34, lon: -83, altFt: 9_000, ground: false, gs: 300, track: 60, vrate: 900, callsign: "XXX124", at: Clock.t, antenna: false)
    let c2 = w.puts.count
    _ = w.list.update(all: [moved])
    await pass(30)
    check(w.puts.count == c2, "a match by itself sends nothing while the app is open")
    let leaving = Task { await w.reporter.leftScreen() }
    await pass(5)
    check(w.puts.count == c2, "nor at the very moment the app leaves")
    await pass(5)
    await leaving.value
    check(w.puts.count == c2 + 1 && (w.lastWatches[0]["matched"] as! [String: Any])["hex"] as? String == "a00001", "but once, some seconds after")
    moved.matched?.last?.lat = 34.4
    moved.matched?.last?.at = Clock.t
    moved.matched?.lastSeenAt = Clock.t
    _ = w.list.update(all: [moved])
    let l2 = Task { await w.reporter.leftScreen() }
    await pass(12); await l2.value
    check(w.puts.count == c2 + 1, "a position alone never does")

    // twelve hours
    await w.reporter.cameForward(); await rest()
    check(w.puts.count == c2 + 1, "opened soon after, nothing goes")
    await pass(43_300)
    await w.reporter.cameForward(); await rest()
    check(w.puts.count == c2 + 2, "opened after 12 hours, it is renewed")

    // the relay lost it
    w.held.have = false; w.held.rev = nil
    await w.reporter.cameForward(); await pass(10)
    check(w.puts.count == c2 + 3, "one the relay no longer has goes again")

    // changed while one is on its way
    w.during = { w.flight("XXX125", number: "XX125") }
    w.flight("XXX126", number: "XX126")
    await pass(20)
    check(w.lastWatches.count == 3 && !w.reporter.saved.listOwed, "a change made during a send goes in one more")
}

@MainActor func emptied() async {
    let w = World("emptied")
    let id = w.flight()
    await w.ready()
    let t = w.testAlert(); _ = w.push(t); _ = w.reporter.arrived(["kind": "watch", "key": t.key])
    var landed = w.saved(id)!
    landed.matched?.hex = "a00001"
    landed.matched?.state = .landed
    landed.matched?.landedAt = Clock.t
    landed.matched?.fired = [.init(moment: .landed, at: Clock.t, certain: true)]
    _ = w.list.update(all: [landed])
    let leaving = Task { await w.reporter.leftScreen() }
    await pass(12); await leaving.value
    check(w.puts.count == 2 && w.puts[1] != nil && w.lastWatches.isEmpty && w.last["watches"] != nil, "the last flight landed: an empty signed list, not a withdrawal")
    check(w.puts[1]!.blob.count <= w.puts[0]!.blob.count, "no longer than a small one")
    await pass(43_300)
    await w.reporter.cameForward(); await pass(10)
    check(w.puts.count == 3 && w.lastWatches.isEmpty, "opened after 12 hours the empty one is renewed too, so that the radar's own flights can come")
    w.held.have = false; w.held.rev = nil
    await w.reporter.cameForward(); await pass(20)
    check(w.puts.count == 4 && w.lastWatches.isEmpty, "and sent again when the relay lost it")
    w.reporter.turn(on: false, unit: nil); await pass(20)
    check(w.puts.count == 5 && w.puts[4] != nil && w.last["test"] == nil && w.last["watches"] != nil && w.last["gone"] as? [String] == [] && w.reporter.saved.running,
          "alerts off with nothing to show: an empty list stays, on a phone the relay allows")
}

@MainActor func takingBack() async {
    let w = World("back")
    w.flight()
    await w.ready()
    await w.refuse()
    w.answers = [.init(status: 409), .init(status: 429, reason: "too_soon"), .init(status: 0)]
    w.reporter.turn(on: false, unit: nil)
    await rest()
    check(w.puts.count == 2 && w.puts[1] == nil && w.reporter.saved.withdrawal != nil && !w.reporter.saved.running, "turned off, the list is taken back; a 409 leaves it owed")
    check(WatchAlertKeys(store: w.memory).current() == .none, "and the key is no longer in use")
    await pass(6)
    check(w.puts.count == 3 && w.reporter.saved.withdrawal != nil, "a 429 too")
    // the app is ended, and started again
    let w2 = World("back", again: w, attach: false)
    w2.reporter.woken()
    await rest()
    check(w2.puts.count == 1 && w2.puts[0] == nil && w2.reporter.saved.withdrawal == nil, "it goes at the next launch, and is settled")
    w2.flight("XXX124", number: "XX124")
    await w2.reporter.cameForward()
    await pass(30)
    check(w2.puts.count == 1, "off, nothing more is sent")
    let inbox = w2.inbox()
    _ = inbox.store.add(WatchAlertInbox.service, "AAAAAAAAAAAAAAAAAAAAAA", Data("nonsense".utf8))
    w2.reporter.woken()
    check(inbox.records() == [] && w2.memory.items[WatchAlertInbox.service]!.isEmpty, "off, what is past its time is still cleared away")

    // back on before it went
    w2.reporter.turn(on: true, unit: UNIT); await pass(8)
    let n = w2.puts.count
    await w2.refuse()
    w2.answers = [.init(status: 0)]
    w2.reporter.turn(on: false, unit: nil); await rest()
    w2.reporter.turn(on: true, unit: UNIT); await pass(20)
    check(w2.puts.count == n + 2 && w2.puts[n] == nil && w2.puts[n + 1] != nil && w2.reporter.saved.withdrawal == nil,
          "switched back on, the withdrawal still owed is dropped and the new list goes")

    // the master switch, or iOS's
    await w2.refuse()
    let m = w2.puts.count
    w2.may = false; w2.reporter.choicesChanged(); await rest()
    check(w2.puts.count == m + 1 && w2.puts[m] == nil && w2.reporter.saved.on, "all alerts off takes it back and leaves the switch as it was")
    w2.may = true; w2.reporter.choicesChanged(); await pass(8)
    check(w2.puts.count == m + 2 && w2.puts[m + 1] != nil && w2.last["test"] != nil, "on again, it goes with a new test")

    // another radar
    let k = w2.last["alert"] as! [String: String]
    w2.reporter.turn(on: true, unit: UNIT2); await pass(8)
    check(w2.puts.count == m + 4 && w2.puts[m + 2] == nil && w2.puts[m + 3]?.unit == UNIT2 && (w2.last["alert"] as! [String: String]) != k,
          "another radar: taken back first, then a list for the new one with a new key")
    // unpaired
    w2.paired = nil; w2.reporter.choicesChanged(); await rest()
    check(w2.reporter.saved.on && w2.puts.count == m + 4, "a list of radars that can't be read changes nothing")
    w2.paired = [UNIT]; w2.reporter.choicesChanged(); await rest()
    check(w2.puts.count == m + 5 && w2.puts[m + 4] == nil && !w2.reporter.saved.on && w2.reporter.saved.unit == nil
          && (w2.memory.items[WatchAlertKeys.service] ?? [:]).isEmpty, "unpaired: taken back, the keys deleted, the switch off, and no other radar taken")

    // given up when the relay must have dropped it by itself
    let x = World("giveup")
    x.flight()
    await x.ready()
    await x.refuse()
    x.answers = Array(repeating: .init(status: 0), count: 500)
    x.reporter.turn(on: false, unit: nil); await rest()
    Clock.f += Double(9 * 86_400); await rest()
    x.reporter.woken(); await rest()
    check(x.reporter.saved.withdrawal == nil, "after eight days there is nothing left to take back")
}

@MainActor func unreadable() async {
    // the phone not unlocked since a restart
    let w = World("locked")
    w.flight()
    await w.ready()
    let n = w.puts.count, keys = w.memory.items
    let w2 = World("locked", again: w)
    w2.memory.locked = true
    w2.reporter.woken()
    w2.flight("XXX124", number: "XX124")
    await w2.reporter.cameForward()
    await pass(100)
    check(w2.puts.isEmpty && w2.memory.items == keys, "the keychain locked: no list, no withdrawal, no new key")
    w2.memory.locked = false
    w2.reporter.woken(); await pass(8)
    check(w2.puts.count == 1 && w2.lastWatches.count == 2 && n == 1, "unlocked, what is owed goes, with the same key")
    check((w2.last["alert"] as! [String: String]) == (w.last["alert"] as! [String: String]), "")

    // the key is gone, and the keychain says so
    w2.memory.items[WatchAlertKeys.service] = [:]
    await w2.reporter.cameForward(); await pass(10)
    check(w2.puts.count == 2 && (w2.last["alert"] as! [String: String]) != (w.last["alert"] as! [String: String]), "a key that is lost is made anew, and the list sent again")

    // the watch file a newer build's, unreadable, or set aside
    let file = w2.dir.appendingPathComponent("watches.json")
    let good = try! Data(contentsOf: file)
    try! Data("{\"v\":9,\"watches\":[]}".utf8).write(to: file)
    let w3 = World("locked", again: w2)
    Clock.f += 50_000
    await w3.reporter.cameForward(); await pass(30)
    check(w3.puts.isEmpty && w3.reporter.saved.running, "a newer build's file: no list and no withdrawal")
    try! FileManager.default.removeItem(at: file)
    try! good.write(to: file)
    try! FileManager.default.setAttributes([.posixPermissions: 0], ofItemAtPath: file.path)
    await w3.reporter.cameForward(); await pass(30)
    check(w3.puts.isEmpty && w3.reporter.saved.running, "one that can't be read: the same")
    try! FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: file.path)
    await w3.reporter.cameForward(); await pass(400)
    check(w3.puts.count == 1, "and once it can, the list goes")

    // a strange radar at the relay
    w3.list.load(now: Clock.t)
    w3.vetted = .stranger
    w3.reporter.testAgain()
    w3.reporter.testAgain(); await pass(20)
    let s = w3.puts.count
    w3.list.remove(w3.list.watches[0].id); await pass(20)
    check(w3.puts.count == s && w3.reporter.notVetted && w3.reporter.saved.listOwed, "nothing is sent while the relay lists a radar this phone never paired with")
    let v3 = w3.vettings
    for _ in 0..<5 { Clock.f += 60; await w3.reporter.lookWhileOpen(); await pass(5) }
    check(w3.vettings == v3 && w3.puts.count == s, "nor is the relay asked about it each minute the app is open: \(w3.vettings - v3)")
    w3.vetted = .yes; w3.reporter.woken(); await pass(10)
    check(w3.puts.count == s + 1 && !w3.reporter.notVetted, "and it goes once that is settled")
}

@MainActor func reinstalled() async {
    let old = World("reinstall-a")
    old.flight()
    await old.ready()
    _ = old.push(old.testAlert())
    let w = World("reinstall-b", attach: false)
    w.memory.items = old.memory.items
    w.reporter.woken()
    await rest()
    check(w.puts.count == 1 && w.puts[0] == nil && w.memory.items.values.allSatisfy(\.isEmpty) && !w.reporter.saved.on,
          "installed again: what the keychain kept is deleted, and an old list taken back")
}

/// The reporter's own file, a newer build's or damaged: neither is an app
/// that was installed again.
@MainActor func ownFile() async {
    let a = World("own")
    let id = a.flight()
    await a.ready()
    let took = a.alert(id, .tookOff, at: Clock.t)
    _ = a.push(took)
    let file = a.dir.appendingPathComponent("alerts.json")
    let aside = a.dir.appendingPathComponent("alerts.corrupt.json")
    let good = try! Data(contentsOf: file), items = a.memory.items

    var state = try! JSONSerialization.jsonObject(with: good) as! [String: Any]
    state["v"] = 2
    for newer in [try! JSONSerialization.data(withJSONObject: state), Data(#"{"v":2,"on":"yes"}"#.utf8)] {
        try! newer.write(to: file)
        let w = World("own", again: a)
        w.reporter.woken()
        w.reporter.choicesChanged()
        w.reporter.turn(on: true, unit: UNIT)
        w.reporter.turn(on: false, unit: nil)
        await w.reporter.look(unit: UNIT)
        await w.reporter.cameForward()
        w.flight("XXX124", number: "XX124")
        await w.reporter.leftScreen()
        await pass(30)
        check(w.puts.isEmpty && w.asks.isEmpty && w.memory.items == items && (try? Data(contentsOf: file)) == newer
              && !w.reporter.offered && !w.tracker.held && !FileManager.default.fileExists(atPath: aside.path),
              "a newer build's state: nothing sent, asked, deleted or written")
        w.list.remove(w.list.watches.last!.id)
    }
    try! good.write(to: file)
    let back = World("own", again: a)
    await back.reporter.cameForward(); await pass(10)
    check(back.reporter.saved.on && back.reporter.saved.running, "and the newer build finds it as it was")

    state["v"] = 1
    state["on"] = "yes"
    for (n, bad) in [Data("nonsense".utf8), Data(), Data(#"{"v":0}"#.utf8), try! JSONSerialization.data(withJSONObject: state)].enumerated() {
        try! bad.write(to: file)
        a.memory.items = items
        a.memory.locked = true
        let w = World("own", again: a)
        w.reporter.woken(); await rest()
        check(w.puts.isEmpty && (try? Data(contentsOf: file)) == bad, "damaged (\(n)), and the keychain locked: nothing yet")
        w.memory.locked = false
        w.answers = [.init(status: 0)]
        w.reporter.woken(); await rest()
        check(w.puts.count == 1 && w.puts[0] == nil && w.reporter.saved.withdrawal != nil && !w.reporter.saved.on && w.reporter.saved.lost == true
              && (try? Data(contentsOf: aside)) == bad, "damaged: set aside, the list taken back, and the person is told it went off")
        check(w.inbox().record(took.key) != nil && WatchAlertKeys(store: w.memory).current() == .none
              && w.push(w.alert(id, .approach, at: Clock.t)).watch != nil, "what was opened is kept, and what is on its way still opens")
        let w2 = World("own", again: w)
        w2.reporter.woken(); await pass(8)
        check(w2.puts.count == 1 && w2.reporter.saved.withdrawal == nil && w2.reporter.saved.lost == true, "both hold across a launch")
        if n == 0 { w2.reporter.lostRead() } else { w2.reporter.turn(on: true, unit: UNIT); await pass(10) }
        check(w2.reporter.saved.lost == nil && w2.reporter.saved.on == (n != 0), "until read, or turned on again")
    }

    // damaged on a phone that never turned it on
    let never = World("own-never")
    await never.reporter.look(unit: UNIT)
    let its = never.dir.appendingPathComponent("alerts.json")
    check(FileManager.default.fileExists(atPath: its.path), "")
    try! Data("nonsense".utf8).write(to: its)
    let n2 = World("own-never", again: never)
    n2.reporter.woken(); await rest()
    check(n2.reporter.saved.lost == nil && !n2.reporter.saved.on, "a phone that never turned it on is told nothing")
}

/// An alert opened while the watch file can't be read is not used up.
@MainActor func applyLater() async {
    for (n, what) in ["a newer build's", "one that can't be read"].enumerated() {
        let a = World("later-\(n)")
        let id = a.flight()
        await a.ready()
        let landed = a.alert(id, .landed, at: Clock.t, more: ["certain": true, "timeEstimated": false])
        _ = a.push(landed)
        let file = a.dir.appendingPathComponent("watches.json")
        let good = try! Data(contentsOf: file)
        if n == 0 {
            try! Data("{\"v\":9,\"watches\":[]}".utf8).write(to: file)
        } else {
            try! FileManager.default.setAttributes([.posixPermissions: 0], ofItemAtPath: file.path)
        }
        var w = World("later-\(n)", again: a)
        check(w.list.readOnly && w.list.watches.isEmpty, "")
        await w.reporter.cameForward()
        check(w.inbox().record(landed.key)?.applied == false, "the watch file \(what): an opened alert is not marked as used")
        if n == 0 {
            try! good.write(to: file)
            w = World("later-\(n)", again: w)       // the newer build again
        } else {
            try! FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: file.path)
            // turned off meanwhile: what was opened is taken in all the same
            w.reporter.turn(on: false, unit: nil); await rest()
            w.list.becameActive(now: Clock.t)
            await w.reporter.cameForward()
        }
        check(w.saved(id)?.matched?.state == .landed && w.saved(id)?.matched?.fired?.map(\.moment) == [.landed]
              && w.inbox().record(landed.key)?.applied == true, "and once it can be read, the flight has landed")
        check(WatchAlertList.why(w.saved(id)!, sharesLocation: false, now: Clock.t) == .over, "so it leaves the radar's list")
        check(w.tracker.banner == nil, "with no banner: the notification said it")
    }
}

// ---- what the radar told of ----------------------------------------------------------------------------------

@MainActor func catchingUp() async {
    let w = World("catch")
    let id = w.flight()
    await w.ready()
    let t = w.testAlert(); _ = w.push(t); _ = w.reporter.arrived(["kind": "watch", "key": t.key])
    let l = Task { await w.reporter.leftScreen() }; await pass(10); await l.value
    check(w.tracker.held, "with the app away the tracker is held")
    let t0 = Clock.t
    let took = w.alert(id, .tookOff, at: t0)
    _ = w.push(took)
    await pass(1_200)
    let near = w.alert(id, .approach, at: t0 + 300, more: ["etaS": 600])
    w.held.missed = [.init(key: took.key, at: t0, blob: took.blob), .init(key: near.key, at: t0 + 300, blob: near.blob),
                     .init(key: "AAAAAAAAAAAAAAAAAAAAAA", at: t0, blob: "nonsense")]
    w.asks = []

    // the app was ended meanwhile: the order at a fresh start
    let w2 = World("catch", again: w, attach: false)
    w2.held = w.held
    w2.model.viewNetwork["a00001"] = { let p = PlaneState(hex: "a00001"); p.cs = "XXX123"; p.lat = 34; p.lon = -83; p.alt = .feet(20_000)
        p.speed = 400; p.isNetwork = true; p.dbFlags = 0; p.realHdg = 60; p.lastSeen = Date(timeIntervalSince1970: Double(Clock.t)); p.fixAt = p.lastSeen; return p }()
    w2.attach()
    check(w2.saved(id)?.matched?.hex == "a00001" && w2.saved(id)?.matched?.airborneAt == t0, "an alert that was shown is taken in before the first tick")
    check(w2.tracker.held && w2.tracker.banner == nil, "and the tracker is held until the rest is")
    w2.tracker.tick(now: Clock.t)
    check(w2.tracker.banner == nil && w2.model.watchMarks.isEmpty, "a tick meanwhile does nothing")
    await w2.reporter.cameForward()
    check(!w2.tracker.held, "then it is let go")
    check(w2.asks.first?.contains(took.key) == true && w2.held.missed.isEmpty && w2.asks.flatMap { $0 }.contains(near.key)
          && w2.asks.flatMap { $0 }.contains("AAAAAAAAAAAAAAAAAAAAAA"), "what was opened is acknowledged, and what can't be")
    check(w2.tracker.away.map(\.id) == [near.key] && w2.tracker.away[0].text.hasPrefix("XX123 was on approach at"), "a missed one is listed, in its later words")
    check(w2.tracker.banner == nil && w2.saved(id)?.matched?.fired?.map(\.moment) == [.tookOff, .approach], "with no banner, and taken in")
    w2.tracker.tick(now: Clock.t); w2.tracker.tick(now: Clock.t + 5)
    check(w2.tracker.banner == nil, "nothing told is raised again by the tracker")

    // the push of a missed one comes after all
    check(w2.push(near).silent, "its push, still on the way, makes no second sound")
    check(!w2.reporter.arrived(["kind": "watch", "key": near.key]) && w2.tracker.banner == nil && w2.tracker.away.count == 1, "nor a banner")
    let w3 = World("catch", again: w2)
    check(w3.tracker.away.count == 1, "it stays listed across launches")
    w3.tracker.dismissAway()
    let w4 = World("catch", again: w3)
    check(w4.tracker.away.isEmpty && w4.tracker.banner == nil, "until read")

    // with the app open
    let landed = w4.alert(id, .landed, at: Clock.t)
    let secret = w4.saved(id)!.secret
    _ = w4.push(landed)
    check(!w4.reporter.arrived(["kind": "watch", "key": landed.key]) && w4.tracker.banner?.said?.contains("probably landed") == true,
          "with the app open there is only the app's banner, in the notification's words")
    w4.tracker.dismissBanner()
    check(!w4.reporter.arrived(["kind": "watch", "key": landed.key]) && w4.tracker.banner == nil, "once")
    check(w4.reporter.arrived(["kind": "watch", "key": "BBBBBBBBBBBBBBBBBBBBBB"]), "one that did not open is shown as it came")

    // a fresh missed one is a banner; a delivered one with no record is not
    let id5 = w4.flight("XXX777", number: "XX777")
    let fresh = w4.alert(id5, .heard, at: Clock.t - 30, hex: "a00007")
    w4.held.missed = [.init(key: fresh.key, at: Clock.t, blob: fresh.blob)]
    await w4.reporter.cameForward()
    check(w4.tracker.banner?.said?.contains("picked up by your radar") == true && w4.tracker.away.isEmpty, "a missed one under ten minutes old is a banner")
    w4.tracker.dismissBanner()

    // the person says it is not that aircraft, or edits the flight
    check(w4.tracker.reject(id5), "")
    let wrong = w4.alert(id5, .approach, at: Clock.t, hex: "a00007")
    _ = w4.push(wrong)
    check(!w4.reporter.arrived(["kind": "watch", "key": wrong.key]) && w4.tracker.banner == nil && w4.saved(id5)?.matched?.hex == nil,
          "an alert about an aircraft the person turned down changes nothing and says nothing")
    let stale = w4.alert(id5, .tookOff, at: Clock.t, hex: "a00008", secret: Data(repeating: 7, count: 32))
    _ = w4.push(stale)
    check(!w4.reporter.arrived(["kind": "watch", "key": stale.key]) && w4.tracker.banner == nil, "nor one for the flight as it was before an edit")

    // the flight is gone from the list
    w4.list.remove(id)
    let gone = w4.alert(id, .landed, at: Clock.t - 3_000, more: ["certain": true], secret: secret)
    w4.memory.items[WatchAlertInbox.service]?[gone.key] = nil
    w4.held.missed = [.init(key: gone.key, at: Clock.t, blob: gone.blob)]
    let w5 = World("catch", again: w4); w5.held = w4.held
    await w5.reporter.cameForward()
    check(w5.tracker.away.count == 1, "one about a flight that has left the list is listed all the same")

    // no answer: let go after five seconds
    let w6 = World("catch", again: w5)
    check(w6.tracker.held, "held at the start")
    await pass(6)
    check(!w6.tracker.held, "and let go after five seconds, answer or none")

    // over 24 hours: too old
    let ancient = w6.alert(id5, .landed, at: Clock.t - 87_000, hex: "a00009")
    w6.held.missed = [.init(key: ancient.key, at: Clock.t, blob: ancient.blob)]
    let away = w6.tracker.away.count
    await w6.reporter.cameForward()
    check(w6.tracker.away.count == away && w6.held.missed.isEmpty, "one over a day old is not shown, and is cleared at the relay")
}

/// Flights on the radar's screen (#168).
@MainActor func showing() async {
    let now = Clock.t
    func flight(_ change: (inout Watch) -> Void) -> Watch {
        var w = WatchRules.make(target: .init(kind: .flight, number: "XX123", date: "2026-01-10", callsign: "XXX123"), role: .following,
                                place: .init(kind: .open), moments: [.landed], now: now, secret: WatchList.randomBytes)!
        var m = Watch.Matched(origin: "QQA", destination: "RDU"); m.originPos = O; m.destinationPos = D
        w.matched = m
        change(&w)
        return w
    }
    func shown(_ change: (inout Watch) -> Void = { _ in }) -> Bool { WatchAlertList.shown(flight(change), now: now) }
    func list(_ w: Watch, alerting: Bool = true) -> [String: Any]? {
        WatchAlertList.make([w], sharesLocation: false, now: now, alerting: alerting).entries.first.map(object)
    }
    let plain = flight { _ in }
    check(plain.showOnRadar && list(plain)?["show"] as? Bool == true, "a new flight says it may be shown")
    check(list(flight { $0.showOnRadar = false })?.keys.contains("show") == false, "a private one never says so: the key is not there")
    check((list(flight { $0.alertsClosed = false })?["moments"] as? [String]) == [] && (list(plain, alerting: false)?["moments"] as? [String]) == []
          && list(plain)?["moments"] as? [String] == ["landed"], "one only shown asks for no moment")
    check(list(flight { $0.showOnRadar = false; $0.alertsClosed = false }) == nil && list(flight { $0.showOnRadar = false }, alerting: false) == nil,
          "private with no alerts, it does not go at all")
    check(shown { $0.moments = [] } && shown { $0.matched = .init(hex: "a00001") } && !shown { $0.matched = nil }
          && !shown { $0.target.callsign = nil }, "an aircraft is enough to show it, with no route; with neither the radar has nothing to go by")
    check(!shown { $0.matched?.state = .landed } && !shown { $0.matched?.over = true } && !shown { $0.matched?.fired = [.init(moment: .landed, at: now)] },
          "one that has landed or is over is not shown")
    var plane = plain; plane.target = .init(kind: .aircraft, hex: "a00002")
    check(WatchAlertList.shown(plane, now: now), "an aircraft in the list is shown too")
    var changed = plane; changed.showOnRadar = false
    check(!WatchAlertList.shown(changed, now: now), "unless the person made it private")
    changed = plane; changed.target = .init(kind: .aircraft, reg: "N12345")
    check(!WatchAlertList.shown(changed, now: now), "or the radar has no address to go by")
    changed = plane; changed.fromRadar = .init(unit: UNIT, id: UUID())
    check(!WatchAlertList.shown(changed, now: now), "or it was saved at that very radar")
    changed = plane; changed.target = .init(kind: .type, typeCode: "A388")
    check(!WatchAlertList.shown(changed, now: now), "a type of the phone's own doesn't go")
    var alert = WatchRules.make(target: .init(kind: .aircraft, hex: "a00002"), place: .init(kind: .radar), moments: [.near], now: now, secret: WatchList.randomBytes)!
    alert.created = now
    alert.showOnRadar = false
    let many = (0..<25).map { i in flight { $0.created = now - i; $0.alertsClosed = false } } + [alert, flight { $0.showOnRadar = false; $0.target.date = "2026-01-11" }]
    let made = WatchAlertList.make(many, sharesLocation: false, now: now)
    check(made.entries.count == 20 && made.entries[0].show == nil && made.entries[0].target.kind == "flight" && made.entries[1].target.kind == "aircraft"
          && made.entries.dropFirst(2).allSatisfy { $0.show == true } && made.out.count == 7, "what alerts comes first: flights only shown never push an alert out")
    changed = plane; changed.created = now - 100
    let mixed = WatchAlertList.make([changed, flight { $0.alertsClosed = false }], sharesLocation: false, now: now)
    check(mixed.entries.map(\.target.kind) == ["flight", "aircraft"] && mixed.entries.allSatisfy { $0.show == true && $0.moments.isEmpty }, "aircraft only shown come after the flights only shown")
    func its(_ i: Int, _ moments: [Watch.Moment], type: Bool = false) -> Watch {
        var w = WatchRules.make(target: type ? .init(kind: .type, typeCode: "A388") : .init(kind: .aircraft, reg: "N12345"), place: .init(kind: .radar, nm: 5), moments: moments, showOnRadar: false,
                                now: now, secret: WatchList.randomBytes)!
        w.fromRadar = .init(unit: UNIT, id: UUID(uuidString: String(format: "00000000-0000-4000-8000-%012d", i))!)
        return w
    }
    let quiet = its(1, []), near = its(2, [.near]), kind = its(3, [.near], type: true)
    let beside = WatchAlertList.make([quiet, near, kind], sharesLocation: false, now: now)
    check(beside.entries.isEmpty && beside.nears == [near, kind].map { .init(id: $0.id, own: $0.fromRadar!.id, secret: $0.secret) } && beside.out == [quiet.id: .noMoments],
          "those saved at the radar go beside the watches, where an older radar passes them over, and only with the alert on")
    check(WatchAlertList.make([near], sharesLocation: false, now: now, alerting: false).nears.isEmpty, "none with the alerts off")
    var short = WatchAlertList.make([near] + (0..<2).map { i in flight { $0.alertsClosed = i == 0 ? nil : false } }, sharesLocation: false, now: now)
    var steps = [[short.entries.count, short.nears.count]]
    while short.shorten() { steps.append([short.entries.count, short.nears.count]) }
    check(steps == [[2, 1], [1, 1], [1, 0], [0, 0]], "too long to send: what is only shown goes first, then the radar's own, then the rest")

    // the relay's switch off: nothing is offered or sent
    let n = World("show-off")
    n.main = UNIT
    n.held = .init(status: 404)
    n.flight(show: true); await pass(10)
    await n.reporter.cameForward(); await n.reporter.leftScreen(); await pass(10)
    check(n.puts.isEmpty && n.asks.count == 1 && n.reporter.showsOn == nil && !n.reporter.saved.running, "not allowed by the relay: asked once, nothing sent, no switch")
    let p = World("show-private")
    p.main = UNIT
    p.flight(); await p.reporter.cameForward(); await pass(10)
    check(p.puts.isEmpty && p.asks.isEmpty, "with only private flights the relay isn't even asked")

    // shared by default, with the alerts off and notifications refused
    let w = World("show")
    w.main = UNIT
    w.may = false
    let id = w.flight(show: true)
    await pass(10)
    check(w.puts.count == 1 && w.puts[0]?.unit == UNIT && w.lastWatches.first?["show"] as? Bool == true && !w.reporter.saved.on,
          "a flight goes to the radar the map reads with no switch turned on, alerts off and notifications refused")
    check(w.last["test"] == nil && w.reporter.testState == .none && (w.lastWatches[0]["moments"] as? [String]) == [], "with no test alert and nothing to tell")
    check(!w.reporter.covering && w.reporter.line(w.saved(id)!) == nil && w.reporter.showsOn?.name == "Example", "no screen says the radar tells of it")
    check(w.reporter.showLine(w.saved(id)!) == "Waiting for your radar", "")
    w.held.collected = Clock.t
    await w.reporter.cameForward()
    check(w.reporter.showLine(w.saved(id)!) == "Waiting for your radar", "collected is the relay's word: the radar may have refused it")
    w.radarHas([])
    await w.reporter.look(unit: nil)
    check(w.reporter.showLine(w.saved(id)!) == "Sent to your radar" && !w.tracker.held, "sent once the radar has answered")

    // found, and taken off, with the app still open
    var found = w.saved(id)!
    found.matched?.hex = "a00001"; found.matched?.state = .waiting
    _ = w.list.update(all: [found]); await pass(10)
    check(w.puts.count == 2 && (w.lastWatches[0]["matched"] as! [String: Any])["hex"] as? String == "a00001", "it goes again when its aircraft is found")
    found.matched?.state = .airborne; found.matched?.airborneAt = Clock.t
    _ = w.list.update(all: [found]); await pass(10)
    check(w.puts.count == 3, "and when it takes off")
    found.matched?.state = .estimated; found.matched?.lastSeenAt = Clock.t
    found.matched?.last = Watch.Heard(lat: 34, lon: -83, altFt: 9_000, ground: false, gs: 300, track: 60, vrate: 900, callsign: "XXX123", at: Clock.t, antenna: false)
    _ = w.list.update(all: [found]); await pass(10)
    check(w.puts.count == 3, "not for its positions, nor what comes after")

    // found while a list is on its way, and with no signal
    w.during = { [unowned w] in
        var f = w.list.watches.last!
        f.matched?.hex = "a00005"; f.matched?.state = .airborne
        _ = w.list.update(all: [f])
    }
    w.flight("XXX124", number: "XX124", show: true); await pass(20)
    check(w.puts.count == 5 && !w.reporter.saved.listOwed, "one found while a list is on its way goes in one more")
    w.answers = Array(repeating: .init(status: 0), count: 3)
    let id6 = w.flight("XXX126", number: "XX126", show: true); await pass(3)
    var g = w.saved(id6)!
    g.matched?.hex = "a00006"; g.matched?.state = .airborne
    let before = w.puts.count
    for i in 0..<4 { g.matched?.lastSeenAt = Clock.t + i; _ = w.list.update(all: [g]) }
    await rest()
    check(w.puts.count == before, "with no signal, being found doesn't try again out of turn")
    await pass(90)
    check(!w.reporter.saved.listOwed && w.lastWatches.count == 3, "and it goes when it can")
    w.list.remove(id6); w.list.remove(w.list.watches.last!.id); await pass(20)

    // alerts on, and off again: the same radar goes on showing it
    w.may = true
    let c = w.puts.count, key = w.last["alert"] as! [String: String]
    w.reporter.turn(on: true, unit: UNIT); await pass(10)
    check(w.puts.count == c + 1 && w.puts[c] != nil && w.last["test"] != nil && w.reporter.testState == .waiting && w.reporter.covering
          && (w.lastWatches[0]["moments"] as! [String]).isEmpty == false && (w.last["alert"] as! [String: String]) == key,
          "alerts turned on while flights are shown: the test goes, with nothing taken back")
    let t = w.testAlert(); _ = w.push(t); _ = w.reporter.arrived(["kind": "watch", "key": t.key])
    check(w.reporter.testState == .worked, "")
    w.reporter.turn(on: false, unit: nil); await pass(10)
    check(w.puts.count == c + 2 && w.puts[c + 1] != nil && w.last["test"] == nil && (w.lastWatches[0]["moments"] as? [String]) == []
          && w.lastWatches[0]["show"] as? Bool == true && !w.reporter.covering && w.reporter.testState == .none, "turned off: still shown, and nothing more is told")
    w.reporter.turn(on: true, unit: UNIT); await pass(10)
    w.may = false; w.reporter.choicesChanged(); await pass(10)
    check(w.puts.last! != nil && w.lastWatches.count == 1 && (w.lastWatches[0]["moments"] as? [String]) == [], "notifications refused: the same")
    w.may = true; w.reporter.choicesChanged(); await pass(10)
    check(w.last["test"] != nil, "and allowed again, a new test")
    w.reporter.turn(on: false, unit: nil); await pass(10)

    // started again, as an earlier version left it
    let again = World("show", again: w)
    again.main = UNIT
    await again.reporter.cameForward(); await pass(10)
    check(again.puts.isEmpty && again.reporter.saved.running && !again.reporter.alerting && !again.tracker.held, "across launches nothing changes")
    let state = try! JSONDecoder().decode(WatchListReporter.Saved.self, from: Data(#"{"v":1,"on":true,"running":true,"rekey":false,"lastAt":0,"listOwed":false,"worked":true,"allowed":true}"#.utf8))
    check(state.running && state.alerting == nil, "a file from before reads as alerting")

    // private, on the flight's page
    var mine = again.saved(id)!
    mine.showOnRadar = false
    check(again.tracker.edited(mine), ""); await pass(10)
    check(again.puts.count == 1 && again.puts[0] != nil && again.lastWatches.isEmpty && again.reporter.showLine(again.saved(id)!) == nil,
          "made private, it leaves the radar's list")
    again.asks = []
    await pass(43_300); await again.reporter.cameForward(); await pass(10)
    check(again.puts.count == 2 && again.puts[1] != nil && again.lastWatches.isEmpty && !again.asks.isEmpty,
          "with nothing shown the radar still has an empty list, renewed after 12 hours: its own flights come to a phone it has one from")
    mine = again.saved(id)!; mine.showOnRadar = true
    check(again.tracker.edited(mine), ""); await pass(10)
    check(again.puts.count == 3 && again.lastWatches.count == 1, "and shown again, it goes back")

    // another radar, and unpaired
    again.reporter.choose(UNIT2); await pass(10)
    check(again.puts.count == 5 && again.puts[3] == nil && again.puts[4]?.unit == UNIT2, "another radar chosen: taken back first, then sent there. One radar at a time")
    again.paired = []; again.main = nil; again.reporter.choicesChanged(); await pass(10)
    check(again.puts.count == 6 && again.puts[5] == nil && !again.reporter.saved.running && again.reporter.saved.unit == nil, "unpaired, it is taken back")

    // private again while the list that shows it is on its way
    let q = World("show-quick")
    q.main = UNIT; q.held.allowed = true
    let quick = q.flight(); await q.reporter.cameForward(); await pass(10)
    q.during = { [unowned q] in var f = q.saved(quick)!; f.showOnRadar = false; _ = q.tracker.edited(f) }
    var on = q.saved(quick)!; on.showOnRadar = true
    _ = q.tracker.edited(on); await pass(20)
    check(q.puts.count == 2 && q.lastWatches.isEmpty && !q.reporter.saved.listOwed, "made private while its list is on its way: another list takes it off at once")

    // the aircraft it had was not its aircraft
    let h = World("show-other")
    h.main = UNIT
    let other = h.flight(show: true); await pass(20)
    var f = h.saved(other)!
    f.matched?.hex = "a00001"; f.matched?.state = .waiting
    _ = h.list.update(all: [f]); await pass(10)
    let plain1 = h.puts.count
    f.matched?.hex = "a00002"
    _ = h.list.update(all: [f]); await pass(10)
    check(h.puts.count == plain1 + 1 && (h.lastWatches[0]["matched"] as! [String: Any])["hex"] as? String == "a00002", "another aircraft is found for it: the radar is told")
    f.matched?.hex = nil; f.matched?.state = nil
    _ = h.list.update(all: [f]); await pass(10)
    check(h.puts.count == plain1 + 2 && (h.lastWatches[0]["matched"] as! [String: Any])["hex"] == nil, "and that it has none, when it turned out not to be its aircraft")

    // alerts were on before flights could be shown
    let e = World("show-early")
    e.main = UNIT
    let early = e.flight()
    await e.ready()
    e.reporter.turn(on: true, unit: UNIT); await pass(10)
    let had = e.puts.count
    let d0 = UserDefaults(suiteName: "stratoscan-show-test-0")!
    d0.removePersistentDomain(forName: "stratoscan-show-test-0")
    defer { d0.removePersistentDomain(forName: "stratoscan-show-test-0") }
    e.list.showFlightsOnce(in: d0); await pass(10)
    check(had > 0 && e.puts.count == had + 1 && e.lastWatches[0]["show"] as? Bool == true, "with alerts on already, flights from before are shown at once, not when the app is left")
    // a copy the tracker still held from before the choice
    var stale = e.saved(early)!
    var priv = stale; priv.showOnRadar = false
    _ = e.list.update(priv)
    stale.matched?.lastSeenAt = Clock.t
    _ = e.list.update(all: [stale])
    check(e.saved(early)!.showOnRadar == false && e.saved(early)!.matched?.lastSeenAt == Clock.t, "what the rules work out never changes whether it is private")

    // cancelled by the airline, or said to have arrived
    let times = Watch.Schedule.End(code: "QQA", sched: now - 3_600), later1 = Watch.Schedule.End(code: "RDU", sched: now + 3_600)
    func status(_ s: String, flying: Bool) -> Bool {
        shown { $0.schedule = .init(fetchedAt: now, status: s, from: times, to: later1); if flying { $0.matched?.hex = "a00001"; $0.matched?.state = .airborne } }
    }
    check(!status("cancelled", flying: false) && !status("arrived", flying: false) && status("cancelled", flying: true) && status("arrived", flying: true),
          "over by the airline's word only while no aircraft is flying it, as in the app's own list")
    check(!shown { $0.matched?.hex = "a00001"; $0.matched?.state = .probablyLanded }, "probably landed is not shown, as in the app's list")

    // unpaired, with another radar paired
    let u = World("show-moved")
    u.main = UNIT
    let moved = u.flight(show: true); await pass(20)
    u.paired = [UNIT2]; u.main = UNIT2; u.reporter.choicesChanged(); await pass(20)
    check(u.puts.count == 2 && u.puts[1] == nil && u.reporter.saved.unit == nil && !u.reporter.saved.running, "unpaired with another radar paired: taken back, and not sent to the other")
    check(u.reporter.picking && u.reporter.picking(for: u.list.watches) && u.reporter.showsOn != nil && u.reporter.showsOn?.name == nil
          && u.reporter.showLine(u.saved(moved)!) == WatchAlertWords.pick, "the person is asked to choose, and may still make a flight private")
    u.flight("XXX124", number: "XX124", show: true); await pass(20)
    await u.reporter.cameForward(); await u.reporter.look(unit: UNIT2); await u.reporter.leftScreen(); await pass(20)
    let u2 = World("show-moved", again: u)
    u2.main = UNIT2
    u2.reporter.woken(); await u2.reporter.cameForward(); await pass(43_300); await u2.reporter.cameForward()
    u2.flight("XXX125", number: "XX125", show: true); await pass(20)
    check(u.puts.count == 2 && u2.puts.isEmpty && u2.reporter.picking, "nothing done in the app, nor starting it again, sends them there")
    u2.paired = [UNIT, UNIT2]; u2.reporter.choicesChanged(); await pass(20)
    check(u2.puts.isEmpty && u2.reporter.picking, "nor does pairing one more")
    u2.reporter.choose("nonsense")
    check(u2.reporter.picking, "a radar not paired here can't be chosen")
    u2.reporter.choose(UNIT2); await pass(20)
    check(u2.puts.count == 1 && u2.puts[0]?.unit == UNIT2 && u2.lastWatches.count == 3 && !u2.reporter.picking && !u2.reporter.saved.on
          && u2.reporter.showLine(u2.saved(moved)!) == "Waiting for your radar", "chosen, they are shown there, with no alerts")

    // the alerts' switch, turned on for a radar the person picked, answers it too
    u2.paired = [UNIT]; u2.main = UNIT; u2.reporter.choicesChanged(); await pass(20)
    check(u2.reporter.picking, "")
    u2.reporter.turn(on: true, unit: nil); await pass(20)
    check(u2.reporter.picking && !u2.reporter.saved.on && u2.puts.count == 2, "alerts can't be turned on for no radar")
    u2.reporter.turn(on: true, unit: UNIT); await pass(20)
    check(!u2.reporter.picking && u2.puts.last!?.unit == UNIT, "")

    // the only one unpaired, then another paired
    u2.paired = []; u2.main = nil; u2.reporter.choicesChanged(); await pass(20)
    let gone = u2.puts.count
    check(u2.puts.last! == nil && !u2.reporter.picking && u2.reporter.showsOn == nil, "with no other radar paired nothing is asked")
    u2.paired = [UNIT2]; u2.main = UNIT2; u2.reporter.choicesChanged(); await pass(20)
    check(u2.puts.count == gone + 1 && u2.puts.last!?.unit == UNIT2 && !u2.reporter.picking, "the next one paired is the main one by itself")
    // two left, and both unpaired before one was picked
    u2.paired = [UNIT]; u2.main = UNIT; u2.reporter.choicesChanged(); await pass(20)
    u2.paired = []; u2.main = nil; u2.reporter.choicesChanged(); await pass(20)
    check(!u2.reporter.picking, "the last one unpaired too: no longer asked")
    u2.paired = [UNIT]; u2.main = UNIT; u2.reporter.choicesChanged(); await pass(20)
    check(u2.puts.last!?.unit == UNIT, "")

    // unpaired before any flight was sent; the map moved to another radar
    let v = World("show-before")
    v.main = UNIT; v.paired = [UNIT]
    v.reporter.woken(); await pass(5)
    v.paired = [UNIT, UNIT2]; v.main = UNIT2; v.reporter.choicesChanged(); await pass(5)
    check(v.reporter.saved.unit == UNIT && v.puts.isEmpty && v.asks.isEmpty, "the first radar stays the main one, wherever the map reads; nothing is sent or asked for it")
    v.paired = [UNIT2]; v.reporter.choicesChanged(); await pass(5)
    v.flight(show: true); await pass(20)
    check(v.puts.isEmpty && v.reporter.picking, "unpaired before any flight was added: a flight added after isn't sent to the other")
    try! Data("nonsense".utf8).write(to: v.dir.appendingPathComponent("alerts.json"))
    let v2 = World("show-before", again: v)
    v2.main = UNIT2
    v2.reporter.woken(); await v2.reporter.cameForward(); await pass(20)
    check(v2.lists.isEmpty && v2.reporter.picking, "its own file damaged: the person says again which radar")

    // the flights already in the list, once
    let names = ["stratoscan-show-test-1", "stratoscan-show-test-2", "stratoscan-show-test-3"]
    func clear() { for n in names { UserDefaults.standard.removePersistentDomain(forName: n) } }
    clear()
    defer { clear() }
    let d = UserDefaults(suiteName: names[0])!, d3 = UserDefaults(suiteName: names[2])!
    let o = World("show-once", attach: false)
    let a = o.flight(), b = o.flight("XXX124", number: "XX124")
    _ = o.list.add(target: .init(kind: .aircraft, hex: "a00002"), place: .init(kind: .radar), moments: [.near], groups: .shared, now: Clock.t)
    o.list.showFlightsOnce(in: d)
    check(o.saved(a)!.showOnRadar && o.saved(b)!.showOnRadar && o.list.watches[2].showOnRadar
          && WatchFile(directory: o.dir).load().watches == o.list.watches, "flights and aircraft from before are shown")
    var off = o.saved(a)!; off.showOnRadar = false
    _ = o.list.update(off)
    o.list.showFlightsOnce(in: d)
    check(!o.saved(a)!.showOnRadar, "once: one made private since stays so")
    let file = o.dir.appendingPathComponent("watches.json"), good = try! Data(contentsOf: file)
    let d2 = UserDefaults(suiteName: names[1])!
    try! Data("{\"v\":9,\"watches\":[]}".utf8).write(to: file)
    WatchList(file: WatchFile(directory: o.dir), now: Clock.t).showFlightsOnce(in: d2)
    try! good.write(to: file)
    let later = WatchList(file: WatchFile(directory: o.dir), now: Clock.t)
    later.showFlightsOnce(in: d2)
    check(later.watches.filter(\.showOnRadar).count == 3, "a list that can't be read is done later")
    // a phone that had the flights' once already: the aircraft get theirs, and no flight changes
    d2.removeObject(forKey: WatchList.aircraftOnceKey)
    let i = later.watches.firstIndex { $0.target.kind == .aircraft }!
    var hid = later.watches[i]; hid.showOnRadar = false; _ = later.update(hid)
    let flightsWere = later.watches.filter { $0.target.kind == .flight }
    later.showFlightsOnce(in: d2)
    check(later.watches[i].showOnRadar && later.watches.filter { $0.target.kind == .flight } == flightsWere, "after an update the aircraft are shown once, and the flights stay as the person left them")
    hid = later.watches[i]; hid.showOnRadar = false; _ = later.update(hid)
    later.showFlightsOnce(in: d2)
    check(!later.watches[i].showOnRadar, "and one made private since stays so")

    // it can't be saved, and the person makes flights private before the next try
    let c1 = World("show-unsaved", attach: false)
    c1.main = UNIT
    c1.reporter.woken()
    let x = c1.flight(show: true), y = c1.flight("XXX124", number: "XX124")
    await pass(20)
    func writable(_ on: Bool) { try! FileManager.default.setAttributes([.posixPermissions: on ? 0o755 : 0o555], ofItemAtPath: c1.dir.path) }
    writable(false)
    defer { writable(true) }
    c1.list.showFlightsOnce(in: d3)
    check(!d3.bool(forKey: WatchList.shownOnceKey) && c1.saved(y)!.showOnRadar
          && WatchFile(directory: c1.dir).load().watches.map(\.showOnRadar) == [true, false], "not saved, it isn't done; the screens say what will be so")
    await pass(20)
    check(c1.lastWatches.count == 1, "and the radar gets nothing that wasn't saved")
    c1.list.showFlightsOnce(in: d3)
    check(!d3.bool(forKey: WatchList.shownOnceKey), "tried again, and still not saved")
    writable(true)
    var hide = c1.saved(y)!; hide.showOnRadar = false
    check(c1.list.update(hide), "")
    let z = c1.flight("XXX125", number: "XX125")
    c1.list.showFlightsOnce(in: d3)
    check(c1.saved(x)!.showOnRadar && !c1.saved(y)!.showOnRadar && !c1.saved(z)!.showOnRadar && d3.bool(forKey: WatchList.shownOnceKey)
          && WatchFile(directory: c1.dir).load().watches == c1.list.watches, "one made private, or added private, before the next try stays private")
    // the same, with no change by the person: the next try does it
    writable(false)
    d3.removeObject(forKey: WatchList.shownOnceKey)
    let c2 = WatchList(file: WatchFile(directory: c1.dir), now: Clock.t)
    c2.showFlightsOnce(in: d3)
    writable(true)
    c2.showFlightsOnce(in: d3)
    check(d3.bool(forKey: WatchList.shownOnceKey) && WatchFile(directory: c1.dir).load().watches.allSatisfy(\.showOnRadar), "with nothing changed meanwhile the next try finishes it")
}

// ---- flights added at the radar's screen (#212) ------------------------------------------------------------

let A = UUID(uuidString: "00000000-0000-4000-8000-00000000000A")!, B = UUID(uuidString: "00000000-0000-4000-8000-00000000000B")!
func theirs(_ id: UUID, _ n: String = "456", date: String = "2026-01-10") -> WatchAlertBox.Shown.Flight {
    .init(id: id, number: "XX" + n, callsign: "XXX" + n, date: date, from: .init(code: "RDU", pos: D), to: .init(code: "QQA", pos: O))
}
extension World {
    /// The radar seals all it has to the phone's newest key, and the relay holds that.
    /// With no `aircraft` it is an older radar, or one that can't tell just now.
    func radarHas(_ flights: [WatchAlertBox.Shown.Flight], aircraft: [WatchAlertBox.Shown.Aircraft]? = nil, at: Int? = nil, unit: String = UNIT, to: [String: String]? = nil, scan: Int? = nil) {
        let to = to ?? sealTo
        let rows = flights.map { f in ["id": f.id.uuidString.lowercased(), "number": f.number, "callsign": f.callsign, "date": f.date,
                                       "from": ["code": f.from.code, "pos": f.from.pos], "to": ["code": f.to.code, "pos": f.to.pos]] as [String: Any] }
        var all = ["v": 1, "at": at ?? Clock.t * 1000, "flights": rows, "later": true] as [String: Any]
        all["aircraft"] = aircraft.map { $0.map { a -> [String: Any] in
            var d: [String: Any] = ["id": a.id.uuidString.lowercased(), "nm": a.nm]
            d["hex"] = a.hex; d["reg"] = a.reg; d["type"] = a.type
            return d } }
        var json = try! JSONSerialization.data(withJSONObject: all)
        if let scan { json = Data(#"{"v":1,"at":\#(at ?? Clock.t * 1000),"flights":[],"scan":\#(scan)}"#.utf8) }
        json += Data(repeating: 0x20, count: WatchAlertBox.shownSize - json.count)
        let blob = try! WatchAlertBox.seal(json, to: .init(rawRepresentation: Data(base64url: to["pub"]!)!), salt: Data(base64url: to["auth"]!)!,
                                           info: WatchAlertBox.shownInfo, about: unit + "\n" + PHONE)
        held.shown = .init(rev: (held.shown?.rev ?? 1_000) + 1, blob: blob)
    }
    var imports: [Watch] { list.watches.filter { $0.fromRadar != nil } }
    var lastGone: [String]? { last["gone"] as? [String] }
}

func reconciling() {
    let now = START
    func run(_ shown: [WatchAlertBox.Shown.Flight], _ watches: [Watch] = [], had: [UUID] = [], gone: [UUID] = [], stood: [RadarFlights.Stood] = []) -> RadarFlights.Outcome {
        RadarFlights.reconcile(shown, watches: watches, had: had, gone: gone, stood: stood, unit: UNIT, now: now, secret: WatchList.randomBytes)!
    }
    func own(_ cs: String, _ date: String, _ is_: Watch.DateIs? = nil) -> Watch {
        WatchRules.make(target: .init(kind: .flight, number: "Q1", date: date, callsign: cs, dateIs: is_), place: .init(kind: .open), moments: [.landed], now: now, secret: WatchList.randomBytes)!
    }
    let one = run([theirs(A)])
    let w = one.add[0]
    check(one.add.count == 1 && one.had == [A] && one.gone.isEmpty && one.drop.isEmpty && w.fromRadar == .init(unit: UNIT, id: A) && w.id != A && w.secret.count == 32,
          "a flight added at the radar comes in, under an id and a secret of this phone's own")
    check(w.moments.isEmpty && !w.showOnRadar && w.role == nil && w.schedule == nil && w.matched?.origin == "RDU" && w.matched?.destinationPos == O && w.matched?.hex == nil
          && w.target.callsign == "XXX456" && w.target.date == "2026-01-10", "it asks for no alert and no place on the screen it came from, and has its route")
    let same = run([theirs(A)], [w], had: [A])
    check(same.add.isEmpty && same.drop.isEmpty && same.had == [A], "already here, it stays as it is")
    check(run([], [w], had: [A]) == .init(drop: [w.id]), "removed at the radar, it goes, and nothing is remembered of it")
    let off = run([theirs(A)], [w], had: [A], gone: [A])
    check(off.add.isEmpty && off.drop == [w.id] && off.gone == [A] && off.had.isEmpty, "taken off here, it stays off while the radar still has it")
    check(run([theirs(B, "7")], [], had: [A], gone: [A]).gone.isEmpty, "and is forgotten once the radar hasn't")
    check(run([theirs(A)], [], had: [A]) == .init(had: [A]), "one this phone dropped by itself doesn't come back")
    let mine = own("XXX0456", "2026-01-10")
    let both = run([theirs(A)], [mine, w], had: [A])
    check(both.add.isEmpty && both.drop == [w.id] && both.had.isEmpty, "the person's own flight of that callsign and day stands for it, and is left alone")
    check(both.stood == [.init(id: A, own: mine.id)] && both.tell.isEmpty, "which one it was is kept")
    var asked = w; asked.moments = [.landed]
    let gave = run([theirs(A)], [mine, asked], had: [A])
    check(gave.tell == [mine.id: [.landed]] && gave.stood == [.init(id: A, own: mine.id, moments: [.landed])], "what was asked of the radar's is asked of theirs")
    check(run([theirs(A)], [mine], stood: gave.stood).stood == gave.stood && run([theirs(A)], [mine], stood: gave.stood).tell.isEmpty, "once")
    let left = run([theirs(A)], [], stood: [.init(id: A, own: nil, moments: [.landed])])
    check(left.add.count == 1 && left.add[0].moments == [.landed] && left.had == [A] && left.stood.isEmpty, "their own removed by them, the radar's comes in, asked the same")
    check(run([theirs(A)], [], stood: gave.stood) == .init(had: [A]), "gone by itself, it was over: the radar's stays out")
    check(run([], [mine], stood: gave.stood).stood.isEmpty, "and nothing is kept once the radar hasn't it")
    check(run([theirs(A)], [own("XXX456", "2026-01-09")]).add.count == 1 && run([theirs(A)], [own("XXX456", "2026-01-10", .arrival)]).add.count == 1, "another day's is another flight")
    var other = w; other.fromRadar?.unit = UNIT2
    check(run([], [other]).drop.isEmpty && run([theirs(A)], [other]).add.count == 1, "another radar's is not this one's to change")
    let old = run([theirs(A, date: "2026-01-02")])
    check(old.add.isEmpty && old.had == [A], "one long over is not brought in")
    check(RadarFlights.reconcile([theirs(A)], watches: [], had: [], gone: [], unit: UNIT, now: now, secret: { _ in nil }) == nil, "with no secret to be had, nothing is done")
}

/// What somebody adds at the radar's screen is told here; a question not answered is asked again.
@MainActor func addedThere() async {
    func said(_ w: World) -> String? { w.tracker.banner.flatMap { if case .added(let on, let more) = $0.kind { "\($0.name)|\(on ?? "")|\(more)" } else { nil } } }
    let w = World("added")
    w.main = UNIT
    await w.reporter.look(unit: UNIT); await pass(20)
    w.radarHas([theirs(A)]); await w.reporter.look(unit: nil); await pass(20)
    check(w.imports.count == 1 && w.tracker.banner == nil, "what the radar had before this phone first asked is no news")
    Clock.f += 60
    w.radarHas([theirs(A), theirs(B, "7")]); await w.reporter.lookWhileOpen(); await pass(20)
    check(w.imports.count == 2 && said(w) == "XX 7|Example|0", "one added there since is told, with the radar's name, without opening the list: \(said(w) ?? "nothing")")
    w.tracker.dismissBanner()
    Clock.f += 60
    let asked = w.shownAsks.count
    await w.reporter.lookWhileOpen(); await w.reporter.lookWhileOpen(); await pass(20)
    check(w.tracker.banner == nil && w.shownAsks.count == asked + 1, "once; and two in a row are one question")
    Clock.f += 60
    w.radarHas([theirs(A)]); await w.reporter.lookWhileOpen(); await pass(20)
    check(w.imports.count == 1 && w.tracker.banner == nil, "one removed there is not")
    Clock.f += 60
    let C = UUID(), E = UUID()
    w.radarHas([theirs(A), theirs(C, "8"), theirs(E, "9")]); await w.reporter.lookWhileOpen(); await pass(20)
    check(said(w)?.hasSuffix("|Example|1") == true, "two together are one line: \(said(w) ?? "nothing")")
    w.tracker.dismissBanner()

    // opened before the phone is on the network
    await w.reporter.leftScreen(); await pass(20)
    Clock.f += 60
    w.radarHas([theirs(A), theirs(C, "8"), theirs(E, "9"), theirs(B, "7")])
    w.relayGone = true
    let n = w.shownAsks.count
    await w.reporter.cameForward(); await pass(1)
    check(w.shownAsks.count == n + 1 && w.imports.count == 3, "(no answer)")
    w.relayGone = false
    await pass(3)
    check(w.shownAsks.count == n + 2 && w.imports.count == 4 && said(w) == "XX 7|Example|0", "asked again two seconds later, and there it is")
    await pass(60)
    check(w.shownAsks.count == n + 2, "and not again once answered: \(w.shownAsks.count - n)")
    await w.reporter.leftScreen(); await pass(20)
    w.relayGone = true
    await w.reporter.cameForward(); await pass(60)
    check(w.shownAsks.count == n + 6, "three times at most: \(w.shownAsks.count - n)")
    await w.reporter.leftScreen(); await pass(20)
    let m = w.shownAsks.count
    await w.reporter.cameForward(); await w.reporter.leftScreen(); await pass(60)
    check(w.shownAsks.count == m + 1, "and not with the app closed: \(w.shownAsks.count - m)")

    // refused until the code is read: what it had all along is no news then either
    let v = World("added-code")
    v.main = UNIT
    v.flight(show: true); await v.reporter.look(unit: UNIT); await pass(20)
    v.radarHas([], scan: v.last["at"] as? Int); await v.reporter.look(unit: nil); await pass(20)
    v.code = Data(0..<16)
    v.reporter.codeRead(UNIT); await pass(20)
    Clock.f += 60
    v.radarHas([theirs(A)]); await v.reporter.look(unit: nil); await pass(20)
    check(v.imports.count == 1 && v.tracker.banner == nil, "nor what a radar had before it took this phone's code")
}

/// The radar takes a list only from a phone that has read its pairing code.
@MainActor func theCode() async {
    let w = World("code")
    w.main = UNIT
    await w.reporter.look(unit: UNIT); await pass(20)
    check(w.last["proof"] as? String == "" && !w.reporter.mustScan(UNIT), "with no key from a code the list says so, and nothing is said of it here yet")
    w.radarHas([theirs(A)]); await w.reporter.look(unit: nil); await pass(20)
    check(w.imports.count == 1 && !w.reporter.mustScan(UNIT), "(an accepted phone has the radar's flights)")
    let f = w.flight(show: true); await pass(20)
    Clock.f += 5
    w.held.collected = Clock.t
    let refused = w.last["at"] as! Int
    w.radarHas([], scan: refused); await w.reporter.look(unit: nil); await pass(20)
    check(w.reporter.mustScan(UNIT) && !w.reporter.mustScan(UNIT2), "the radar says to scan its code: it is said of that radar alone")
    check(w.imports.count == 1, "and that takes no flight away")
    check(w.reporter.showLine(w.saved(f)!) == "Waiting for your radar", "a list it won't take is not called sent to it")
    w.held.allowed = false; await w.reporter.look(unit: nil)
    check(!w.reporter.mustScan(UNIT), "never said while the relay doesn't allow this phone")
    w.held.allowed = true; await w.reporter.look(unit: nil)
    check(w.reporter.mustScan(UNIT), "(allowed again)")
    let n = w.puts.count
    w.code = Data(0..<16)
    w.reporter.codeRead(UNIT2); await pass(20)
    check(w.reporter.mustScan(UNIT) && w.puts.count == n, "another radar's code changes nothing here")
    w.reporter.codeRead(UNIT); await pass(20)
    check(!w.reporter.mustScan(UNIT) && w.puts.count == n + 1
          && w.last["proof"] as? String == WatchAlertBox.proof(key: w.code!, unit: UNIT, phone: PHONE), "scanned: a list with the proof goes at once, and the line goes")
    let stale = w.held.shown
    w.flight("XXX130", number: "XX130", show: true); await pass(20)
    await w.reporter.look(unit: nil); await pass(20)
    check(w.held.shown == stale && w.shownAsks.last == 0 && !w.reporter.mustScan(UNIT), "the old answer read once more doesn't bring the line back")
    Clock.f += 5
    w.radarHas([], scan: refused); await w.reporter.look(unit: nil); await pass(20)
    check(!w.reporter.mustScan(UNIT), "nor one the radar sealed since, of a list from before the scan")
    w.held.collected = Clock.t; await w.reporter.look(unit: nil)
    check(w.reporter.showLine(w.saved(f)!) == "Waiting for your radar", "but nothing is called sent until the radar takes it")
    Clock.f += 5
    w.radarHas([], scan: w.last["at"] as? Int); await w.reporter.look(unit: nil); await pass(20)
    check(w.reporter.mustScan(UNIT), "one of a list with the new proof does: the scan did not help")
    w.reporter.codeRead(UNIT); await pass(20)
    let raw = String(decoding: try! JSONSerialization.data(withJSONObject: w.last), as: UTF8.self)
    check(!raw.contains(w.code!.base64urlString), "the key itself is never in it")
    Clock.f += 5
    w.radarHas([theirs(A)]); await w.reporter.look(unit: nil); await pass(20)
    check(!w.reporter.mustScan(UNIT) && w.imports.count == 1, "and the radar's flights come as before")
    w.held.collected = Clock.t; await w.reporter.look(unit: nil)
    check(w.reporter.showLine(w.saved(f)!) == "Sent to your radar", "and then it is sent")

    // the code read before the radar's old answer was ever fetched
    let v = World("code-late")
    v.main = UNIT
    v.flight(show: true); await v.reporter.look(unit: UNIT); await pass(20)
    v.radarHas([], scan: v.last["at"] as? Int)
    v.code = Data(0..<16)
    Clock.f += 5
    v.reporter.codeRead(UNIT); await pass(20)
    await v.reporter.look(unit: nil); await pass(20)
    check(!v.reporter.mustScan(UNIT), "an old answer not fetched before the scan is no news either")
}

/// What was saved before a radar became the main one shows there once the person has said so.
@MainActor func theQuestion() async {
    func craft(_ w: World) -> UUID {
        guard case .added(let a) = w.list.add(target: .init(kind: .aircraft, hex: "a00002", reg: "N12345"), place: .init(kind: .radar), moments: [.near],
                                              dbFlags: nil, rarePrivate: nil, category: nil, showOnRadar: true, groups: .shared, now: Clock.t) else { fatalError("not added") }
        return a.id
    }
    func said(_ w: World) -> String { String(decoding: try! JSONSerialization.data(withJSONObject: w.lists), as: UTF8.self) }
    let ids = ["XX123", "XXX123", "N12345", "a00002"]

    let w = World("ask")
    w.says = nil; w.main = UNIT
    let f = w.flight(show: true), a = craft(w)
    await w.reporter.look(unit: UNIT); await pass(20)
    check(w.reporter.question == .init(unit: UNIT, name: "Example"), "with something saved and a new main radar, the person is asked")
    check(w.puts.count == 1 && w.lastWatches.isEmpty && !ids.contains { said(w).contains($0) }, "until then its list names nothing of what is saved")
    check(w.reporter.showLine(w.saved(f)!) == "Not sent yet" && !w.reporter.showsSaved && w.reporter.trackLine(hasRoute: true) == "Saved, with alerts while StratoScan is open", "and no screen says it shows")
    w.radarHas([theirs(A)]); await w.reporter.look(unit: nil); await pass(20)
    check(w.imports.count == 1 && w.reporter.question?.unit == UNIT, "the radar's own come in meanwhile")
    // alerts turned on: still nothing of what is saved but the radar's own
    w.reporter.turn(on: true, unit: UNIT); await pass(20)
    var its = w.imports[0]; its.moments = [.landed]
    check(w.tracker.edited(its), ""); await pass(20)
    check(w.last["test"] != nil && w.lastWatches.count == 1 && w.lastWatches[0]["own"] as? String == A.uuidString && !ids.contains { said(w).contains($0) } && !w.reporter.asks(w.saved(f)!),
          "nor with alerts turned on: only what that radar knows of")
    w.reporter.turn(on: false, unit: nil); await pass(20)
    let again = World("ask", again: w)
    again.says = nil; again.main = UNIT
    await again.reporter.cameForward(); await pass(20)
    check(again.reporter.question?.unit == UNIT, "not answered, it is asked at the next launch")
    again.reporter.answer(show: true, for: UNIT2)
    check(again.reporter.question?.unit == UNIT, "an answer for another radar is none")
    again.reporter.answer(show: true, for: UNIT); await pass(20)
    check(again.lastWatches.count == 2 && again.lastWatches.allSatisfy { $0["show"] as? Bool == true } && again.reporter.question == nil && again.reporter.showsSaved, "\"Show them\": they go")
    let third = World("ask", again: again)
    third.says = nil; third.main = UNIT
    await third.reporter.cameForward(); third.flight("XXX124", number: "XX124", show: true); await pass(20)
    check(third.reporter.question == nil && third.lastWatches.count == 3, "answered, it is not asked again, at a launch or for what is added later")
    // another main radar, and back
    third.reporter.choose(UNIT2); await pass(20)
    check(third.reporter.question?.unit == UNIT2 && third.puts.last!?.unit == UNIT2 && third.lastWatches.isEmpty, "another main radar is another question")
    third.reporter.choose(UNIT); await pass(20)
    check(third.reporter.question == nil && third.lastWatches.count == 3, "the first one's answer still stands")
    third.paired = [UNIT2]; third.reporter.choicesChanged(); await pass(5)
    third.paired = [UNIT, UNIT2]; third.reporter.choose(UNIT); await pass(20)
    check(third.reporter.question?.unit == UNIT && third.lastWatches.isEmpty, "unpaired and paired again, it is asked again")

    // "Keep them private"
    third.reporter.answer(show: false, for: UNIT); await pass(20)
    check(third.reporter.question == nil && third.list.watches.allSatisfy { !$0.showOnRadar } && third.lastWatches.isEmpty && third.saved(a) != nil, "\"Keep them private\": all that is saved is made private, and none goes")
    check(WatchFile(directory: third.dir).load().watches == third.list.watches && third.tracker.current(f)?.showOnRadar == false, "in the file and in the tracker's own copy too")
    let new = third.flight("XXX125", number: "XX125", show: true); await pass(20)
    check(third.reporter.question == nil && third.lastWatches.count == 1 && third.lastWatches[0]["id"] as? String == new.uuidString, "one added later shows, by its own switch")

    // nothing saved: nothing to ask, then or later
    let e = World("ask-empty")
    e.says = nil; e.main = UNIT
    await e.reporter.look(unit: UNIT); await pass(20)
    check(e.reporter.question == nil && e.reporter.showsOn?.name == "Example", "with nothing saved nothing is asked, and the switch is there for what is added")
    e.radarHas([theirs(A)]); await e.reporter.look(unit: nil); e.flight(show: true); await pass(20)
    check(e.reporter.question == nil && e.lastWatches.count == 1, "which then goes")
    let r = World("ask-radars")
    r.says = nil; r.main = UNIT
    r.memory.items = e.memory.items
    await r.reporter.look(unit: UNIT); await pass(20)
    r.radarHas([theirs(A)]); await r.reporter.look(unit: nil); await pass(20)
    check(r.imports.count == 1 && r.reporter.question == nil, "nor for what was added at the radar itself")

    // not allowed by the relay: nothing is asked; private only: nothing either
    let n = World("ask-no")
    n.says = nil; n.main = UNIT; n.held.allowed = false
    let p = n.flight(show: true); await n.reporter.look(unit: UNIT); await pass(20)
    check(n.reporter.question == nil && n.puts.isEmpty, "a phone the relay doesn't allow is not asked")
    var hid = n.saved(p)!; hid.showOnRadar = false; _ = n.tracker.edited(hid)
    n.held.allowed = true; await n.reporter.look(unit: UNIT); await pass(20)
    check(n.reporter.question == nil && n.puts.count == 1 && n.lastWatches.isEmpty, "nor is one with everything private")
    n.reporter.turn(on: true, unit: UNIT); await pass(20)
    check(n.reporter.question == nil && n.lastWatches.count == 1 && n.lastWatches[0]["show"] == nil, "alerts turned on for private ones need no answer: they were asked for")

    // it can't be saved
    let u = World("ask-unsaved")
    u.says = nil; u.main = UNIT
    let kept = u.flight(show: true); await u.reporter.look(unit: UNIT); await pass(20)
    try! FileManager.default.setAttributes([.posixPermissions: 0o555], ofItemAtPath: u.dir.path)
    u.reporter.answer(show: false, for: UNIT); await pass(20)
    try! FileManager.default.setAttributes([.posixPermissions: 0o755], ofItemAtPath: u.dir.path)
    check(u.reporter.question == nil && u.saved(kept)!.showOnRadar && u.lastWatches.isEmpty, "an answer that can't be saved sends nothing")
    await u.reporter.cameForward(); await pass(20)
    check(u.reporter.question?.unit == UNIT && u.lastWatches.isEmpty, "and is asked for again when the app is next opened")

    // a phone that shared, or had alerts on, before this was asked
    for (n, fields) in [["running": true], ["on": true]].enumerated() {
        let old = World("ask-old-\(n)")
        old.main = UNIT
        old.flight(show: true); await old.ready(); await pass(20)
        let file = old.dir.appendingPathComponent("alerts.json")
        var j = try! JSONSerialization.jsonObject(with: Data(contentsOf: file)) as! [String: Any]
        check((j["answered"] as? [String]) == [UNIT], "")
        j["answered"] = nil; j["on"] = false; j["running"] = false
        j.merge(fields) { $1 }
        try! JSONSerialization.data(withJSONObject: j).write(to: file)
        let now = World("ask-old-\(n)", again: old)
        now.says = nil; now.main = UNIT
        await now.reporter.cameForward(); now.flight("XXX124", number: "XX124", show: true); await pass(20)
        check(now.reporter.question == nil && now.lastWatches.count == 2 && now.reporter.saved.answered == [UNIT], "already on for that radar, it goes on and nothing is asked (\(fields.keys.first!))")
    }
}

/// The relay's list no longer has the main radar; an item made private before the relay knows.
@MainActor func unlistedAndPrivate() async {
    let w = World("unlisted")
    w.main = UNIT
    let id = w.flight(show: true); await pass(20)
    check(w.puts.count == 1 && w.unlisted == 0 && w.reporter.showsSaved && !w.reporter.changeNotSent, "")
    // the relay stops allowing the phone, and the radar may still have the list
    w.held.allowed = false; await w.reporter.look(unit: nil)
    check(!w.reporter.offered && w.reporter.showsOn?.name == "Example", "not allowed any more, with a list out: the switch stays in sight")
    w.answers = [.init(status: 403, reason: "not_allowed")]
    var hid = w.saved(id)!; hid.showOnRadar = false
    check(w.tracker.edited(hid), ""); await pass(20)
    check(w.reporter.showLine(w.saved(id)!) == "Not sent yet" && w.reporter.changeNotSent, "made private, and not taken by the relay: it says so")
    w.reporter.woken(); await pass(20)
    check(w.reporter.showLine(w.saved(id)!) == nil && !w.reporter.changeNotSent && w.lastWatches.isEmpty, "until it is")
    let b = w.flight("XXX124", number: "XX124", show: true); await pass(20)
    w.answers = [.init(status: 0)]
    w.list.remove(b); await pass(3)
    check(w.reporter.changeNotSent, "the same for one removed")
    await pass(20)
    check(!w.reporter.changeNotSent, "")
    // taken back, and not yet confirmed
    w.reporter.turn(on: true, unit: UNIT); await pass(20)
    w.held.allowed = false; await w.reporter.look(unit: nil)
    w.answers = [.init(status: 0)]
    w.reporter.turn(on: false, unit: nil); await rest()
    check(!w.reporter.saved.running && w.reporter.showsOn != nil && w.reporter.showLine(w.saved(id)!) == WatchAlertWords.ending, "being taken back: the switch stays, and it says so")
    await pass(20)
    check(w.reporter.showsOn == nil && w.reporter.showLine(w.saved(id)!) == nil, "taken back, it goes")

    // unpaired at the radar
    let v = World("unlisted-gone")
    v.main = UNIT
    v.flight(show: true); await pass(20)
    let n = v.puts.count
    v.vetted = .gone
    v.onUnlisted = { [unowned v] in v.paired = [UNIT2]; v.main = UNIT2; v.reporter.choicesChanged() }
    v.flight("XXX124", number: "XX124", show: true); await pass(20)
    check(v.unlisted == 1 && v.reporter.saved.unit == nil && v.reporter.picking && !v.reporter.notVetted, "the relay no longer lists the main radar: the radars are read again, with no word of an unknown one")
    check(v.puts.count == n + 1 && v.puts.last! == nil, "and no other radar gets the list")
    let k = World("unlisted-kept")
    k.main = UNIT
    k.vetted = .gone
    k.flight(show: true); await pass(400)
    check(k.unlisted == 1 && !k.reporter.notVetted && k.lists.isEmpty && k.reporter.saved.listOwed, "they could not be read: nothing goes, and it is not asked over and over")
}

@MainActor func fromTheRadar() async {
    let w = World("radar")
    w.main = UNIT
    await w.reporter.cameForward(); await pass(20)
    check(w.puts.isEmpty && w.asks.isEmpty, "a phone not known to be allowed, with no flight, neither sends nor asks")
    await w.reporter.look(unit: UNIT); await pass(20)
    check(w.puts.count == 1 && w.lastWatches.isEmpty && w.lastGone == [] && w.last["test"] == nil && !w.reporter.covering && w.shownAsks == [nil],
          "allowed, it leaves the radar an empty list, with alerts off")
    w.radarHas([theirs(A), theirs(B, "7")])
    await w.reporter.look(unit: nil); await pass(20)
    check(w.imports.count == 2 && w.list.watches.count == 2 && w.puts.count == 1 && w.shownAsks == [nil, 0], "both flights come in, and no list goes for it")
    check(w.reporter.addedOn(w.imports[0]) == "Added on Example" && WatchAlertWords.addedOn(nil) == "Added on the radar", "and say where they were added")
    let onDisk = try! String(contentsOf: w.dir.appendingPathComponent("alerts.json"), encoding: .utf8)
    // whole words: the random ids beside them may well hold a "456"
    check(onDisk.range(of: #"\b[A-Z]*456\b|\bRDU\b"#, options: .regularExpression) == nil, "what is kept of it beside the list names no flight")
    let c = w.imports
    await w.reporter.look(unit: nil)
    check(w.shownAsks.last! == w.held.shown!.rev && w.imports == c, "what was read is not asked for again")
    w.tracker.tick(now: Clock.t); await rest()
    check(w.tracker.banner == nil && w.model.flightClient.finds.isEmpty, "nothing is told of them, and no airline times are looked up")
    let d = UserDefaults(suiteName: "stratoscan-radar-test")!
    d.removePersistentDomain(forName: "stratoscan-radar-test")
    defer { d.removePersistentDomain(forName: "stratoscan-radar-test") }
    w.list.showFlightsOnce(in: d)
    check(w.imports.allSatisfy { !$0.showOnRadar }, "nor are they sent back to be shown")

    // what must not delete anything
    let good = w.held
    w.held.shown = nil
    await w.reporter.look(unit: nil)
    w.relayGone = true; await w.reporter.look(unit: nil); w.relayGone = false
    w.held.status = 404; await w.reporter.look(unit: nil); w.held = good
    await w.reporter.look(unit: nil)
    w.radarHas([], at: Clock.t * 1000 - 999_000); await w.reporter.look(unit: nil)
    check(w.imports.count == 2, "no answer, a 404, nothing new, and an older word from the radar: nothing goes")
    w.radarHas([], at: (Clock.t + 700) * 1000); await w.reporter.look(unit: nil)
    w.radarHas([], unit: UNIT2); await w.reporter.look(unit: nil)
    w.held.shown = .init(rev: w.held.shown!.rev + 1, blob: String(repeating: "A", count: WatchAlertBox.shownChars)); await w.reporter.look(unit: nil)
    check(w.imports.count == 2 && w.reporter.saved.radar?.rev == w.held.shown?.rev, "nor for one from too far ahead, from another radar, or that doesn't open; and none is asked for twice")
    w.memory.locked = true
    w.radarHas([]); await w.reporter.look(unit: nil)
    w.memory.locked = false
    check(w.imports.count == 2, "nor while the keychain is locked")
    let file = w.dir.appendingPathComponent("watches.json"), bytes = try! Data(contentsOf: file), rev0 = w.reporter.saved.radar?.rev
    try! Data("{\"v\":9,\"watches\":[]}".utf8).write(to: file)
    await w.reporter.look(unit: nil)
    try! bytes.write(to: file)
    check(w.imports.count == 2 && w.reporter.saved.radar?.rev == rev0, "nor with a watch file that can't be read: it is asked for again")
    w.radarHas([theirs(A), theirs(B, "7")]); await w.reporter.look(unit: nil)

    // alerts for one, on this phone alone
    w.reporter.turn(on: true, unit: UNIT); await pass(10)
    check(w.lastWatches.isEmpty, "with alerts on they are still not in the list")
    var a = w.imports.first { $0.fromRadar?.id == A }!
    a.moments = [.landed]
    check(w.tracker.edited(a), ""); await pass(10)
    check(w.lastWatches.count == 1 && w.lastWatches[0]["own"] as? String == A.uuidString && w.lastWatches[0]["show"] == nil && w.lastWatches[0]["moments"] as! [String] == ["landed"],
          "one turned on here goes, tied to the radar's flight")
    check(w.reporter.saved.radar?.rev == 0, "after a change of the person's the radar's flights are read again")
    await w.reporter.look(unit: nil); await pass(5)
    check(w.imports.count == 2 && w.imports.first { $0.fromRadar?.id == A }?.moments == [.landed], "and the choice is kept")

    // taken off here, with no signal
    let n = w.puts.count
    w.answers = Array(repeating: .init(status: 0), count: 2)
    check(w.reporter.takeOff(w.imports.first { $0.fromRadar?.id == A }!, from: w.list), "")
    await pass(4)
    check(w.imports.count == 1 && w.reporter.saved.listOwed && w.reporter.saved.radar?.gone == [A], "taken off: gone here at once, and owed to the radar")
    await w.reporter.look(unit: nil)
    check(w.imports.count == 1, "the radar still has it, and it doesn't come back")
    let w2 = World("radar", again: w)
    w2.main = UNIT
    await w2.reporter.cameForward(); await pass(20)
    check(w.puts.count > n && w2.lastGone == [A.uuidString] && w2.lastWatches.isEmpty && !w2.reporter.saved.listOwed, "it goes with the next list, across a restart")
    let k = w2.puts.count
    w2.inherited = w2.sealTo
    w2.radarHas([theirs(B, "7")]); await w2.reporter.look(unit: nil); await pass(10)
    check(w2.reporter.saved.radar?.gone == [] && w2.puts.count == k && w2.imports.count == 1, "the radar has done so: forgotten here, with no list for that")

    // removed at the radar
    w2.radarHas([]); await w2.reporter.look(unit: nil); await pass(10)
    check(w2.imports.isEmpty && w2.puts.count == k, "removed at the radar, it goes here, silently")

    // dropped by the app itself: not the person's word
    w2.radarHas([theirs(B, "7")]); await w2.reporter.look(unit: nil)
    w2.reporter.saved.radar.map { check($0.had == [B], "") }
    w2.radarHas([theirs(A), theirs(B, "7")]); await w2.reporter.look(unit: nil)
    w2.list.remove(w2.imports.first { $0.fromRadar?.id == A }!.id, by: .itself); await pass(10)
    w2.radarHas([theirs(A), theirs(B, "7")]); await w2.reporter.look(unit: nil)
    check(w2.imports.map { $0.fromRadar!.id } == [B] && w2.reporter.saved.radar?.gone == [], "one the app drops by itself is not taken off the radar, and doesn't return")

    // it can't be saved
    try! FileManager.default.setAttributes([.posixPermissions: 0o555], ofItemAtPath: w2.dir.path)
    let kept = w2.reporter.saved
    check(!w2.reporter.takeOff(w2.imports[0], from: w2.list) && w2.imports.count == 1 && w2.reporter.saved == kept, "taking off that can't be saved is said to have failed, and nothing is noted")
    w2.radarHas([]); await w2.reporter.look(unit: nil)
    check(w2.imports.count == 1 && w2.reporter.saved.radar == kept.radar, "nor is what the radar said, until it can be")
    try! FileManager.default.setAttributes([.posixPermissions: 0o755], ofItemAtPath: w2.dir.path)
    await w2.reporter.look(unit: nil)
    check(w2.imports.isEmpty, "then it is")

    // the person's own of the same flight stands for it
    w2.reporter.turn(on: true, unit: UNIT); await pass(10)
    w2.radarHas([theirs(A)]); await w2.reporter.look(unit: nil)
    var c1 = w2.imports[0]; c1.moments = [.landed]
    check(w2.tracker.edited(c1), ""); await pass(10)
    let dup = w2.flight("XXX456", number: "XX456", moments: [.tookOff])
    w2.radarHas([theirs(A)]); await w2.reporter.look(unit: nil); await pass(20)
    check(w2.imports.isEmpty && w2.saved(dup)!.moments == [.tookOff, .landed] && w2.lastWatches.contains { ($0["callsign"] as? String ?? ($0["target"] as? [String: Any])?["callsign"] as? String) == "XXX456" && ($0["moments"] as! [String]) == ["took_off", "landed"] },
          "added by the person too: theirs takes its place and its alerts, and the radar is told")
    w2.list.remove(dup)
    w2.radarHas([theirs(A)]); await w2.reporter.look(unit: nil); await pass(10)
    check(w2.imports.count == 1 && w2.imports[0].moments == [.landed], "undone, the radar's is back with its alerts")
    let dup2 = w2.flight("XXX456", number: "XX456")
    w2.radarHas([theirs(A)]); await w2.reporter.look(unit: nil)
    w2.list.remove(dup2, by: .itself)
    w2.radarHas([theirs(A)]); await w2.reporter.look(unit: nil); await pass(10)
    check(w2.imports.isEmpty && w2.reporter.saved.radar?.stood == [] && w2.reporter.saved.radar?.had == [A], "theirs over and gone by itself: the radar's doesn't come back as a flight to come")

    // a list from before the app could show these
    let had0 = w2.puts.count
    w2.reporter.saved.sent.map { check($0.gone != nil, "") }
    let state = w2.dir.appendingPathComponent("alerts.json")
    var j = try! JSONSerialization.jsonObject(with: Data(contentsOf: state)) as! [String: Any]
    var sent0 = j["sent"] as! [String: Any]; sent0["gone"] = nil; j["sent"] = sent0; j["radar"] = nil
    try! JSONSerialization.data(withJSONObject: j).write(to: state)
    let w3 = World("radar", again: w2)
    w3.main = UNIT
    w3.held = w2.held
    w3.held.shown = nil
    await w3.reporter.cameForward(); await pass(20)
    check(w3.puts.count == 1 && w3.lastGone == [], "a list the older app sent goes again when this one is first opened, however new")
    await w3.reporter.cameForward(); await pass(20)
    check(w3.puts.count == 1 && had0 > 0, "once")
    await afterOlder(w3)
}

@MainActor func afterOlder(_ w2: World) async {
    w2.inherited = w2.sealTo
    // another main radar, and none
    w2.radarHas([theirs(B, "7")]); await w2.reporter.look(unit: nil)
    let mine = w2.flight("XXX999", number: "XX999")
    check(w2.imports.count == 1, "")
    w2.reporter.turn(on: true, unit: UNIT2); await pass(20)
    check(w2.imports.isEmpty && w2.saved(mine) != nil && w2.reporter.saved.radar == nil && w2.lastGone == [], "another main radar: the first one's flights go, the person's own stay")
    w2.held.shown = nil
    w2.radarHas([theirs(A)], unit: UNIT2); await w2.reporter.look(unit: nil)
    check(w2.imports.count == 1 && w2.imports[0].fromRadar?.unit == UNIT2, "and the new one's come")
    w2.paired = nil; w2.reporter.choicesChanged(); await pass(5)
    check(w2.imports.count == 1, "radars that can't be read now drop nothing")
    w2.paired = [UNIT]; w2.reporter.choicesChanged(); await pass(20)
    check(w2.imports.isEmpty && w2.saved(mine) != nil && w2.reporter.saved.radar == nil, "unpaired, they go")
}

// ---- aircraft and types saved at the radar's screen ----------------------------------------------------------

func craft(_ id: UUID, hex: String? = "a00001", reg: String? = "N12345", type: String? = nil, nm: Int = 10) -> WatchAlertBox.Shown.Aircraft {
    type == nil ? .init(id: id, hex: hex, reg: reg, type: nil, nm: nm) : .init(id: id, hex: nil, reg: nil, type: type, nm: nm)
}

func reconcilingAircraft() {
    let now = START
    func run(_ shown: [WatchAlertBox.Shown.Aircraft], _ watches: [Watch] = [], had: [UUID] = [], gone: [UUID] = [], stood: [RadarFlights.Stood] = []) -> RadarFlights.Outcome {
        RadarFlights.reconcile(shown, watches: watches, had: had, gone: gone, stood: stood, unit: UNIT, now: now, secret: WatchList.randomBytes)!
    }
    func own(_ t: Watch.Target, _ moments: [Watch.Moment] = [.near]) -> Watch { WatchRules.make(target: t, place: .init(kind: .radar), moments: moments, now: now, secret: WatchList.randomBytes)! }
    let new = run([craft(A), craft(B, type: "A388", nm: 20)])
    let p = new.add[0], t = new.add[1]
    check(new.add.count == 2 && new.had == [A, B] && p.target == .init(kind: .aircraft, hex: "a00001", reg: "N12345") && t.target == .init(kind: .type, typeCode: "A388") && t.place.nm == 20
          && [p, t].allSatisfy { $0.moments.isEmpty && !$0.showOnRadar && $0.fromRadar?.unit == UNIT && $0.place.kind == .radar && $0.secret.count == 32 },
          "an aircraft and a type saved at the radar come in, with no alert asked for, as its flights do")
    check(run([craft(A), craft(B, type: "A388", nm: 20)], [p, t], had: [A, B]) == .init(had: [A, B]), "already here, they stay as they are")
    check(run([], [p, t], had: [A, B]) == .init(drop: [p.id, t.id]), "removed at the radar, they go")
    let off = run([craft(A)], [p], had: [A], gone: [A])
    check(off.add.isEmpty && off.drop == [p.id] && off.gone == [A], "taken off here, it stays off while the radar still has it")
    check(run([craft(A)], [], had: [A]) == .init(had: [A]), "one this phone dropped by itself doesn't come back")
    var bare = p; bare.target.hex = nil; bare.moments = [.near]
    let known = run([craft(A, nm: 5)], [bare], had: [A])
    check(known.add.isEmpty && known.drop.isEmpty && known.change.count == 1 && known.change[0].id == bare.id && known.change[0].target.hex == "a00001" && known.change[0].place.nm == 5
          && known.change[0].moments == [.near], "its address once heard, and another distance, are taken on; the alert stays the person's")
    for mine in [own(.init(kind: .aircraft, hex: "A00001")), own(.init(kind: .aircraft, reg: "n-12345")), own(.init(kind: .aircraft, hex: "a00001", reg: "N54321"))] {
        var asked = p; asked.moments = [.near]
        let both = run([craft(A)], [mine, asked], had: [A])
        check(both.add.isEmpty && both.drop == [p.id] && both.stood == [.init(id: A, own: mine.id, moments: [.near])] && both.tell == [mine.id: [.near]], "saved on both sides it is one entry, the person's own")
    }
    // only typed there: nobody has said which it is, so nothing tells when it is a hidden one
    let typed = run([craft(A, hex: nil)]).add[0]
    check(typed.fromSearch == true && p.fromSearch == nil && t.fromSearch == nil, "one the radar doesn't know is kept as one made from a search is")
    check(run([craft(A, hex: nil)], [typed], had: [A]).change.isEmpty && run([craft(A)], [typed], had: [A]).change.first?.fromSearch == nil, "until the radar says which it is")
    check(run([craft(A)], [own(.init(kind: .aircraft, hex: "a00002", reg: "N12345"))]).add.count == 1, "another address is another aircraft, whatever its tail number")
    check(run([craft(B, type: "A388")], [own(.init(kind: .aircraft, hex: "a00001", reg: "A388"))]).add.count == 1, "a type is not a tail number")
    var other = p; other.fromRadar?.unit = UNIT2
    check(run([], [other]).drop.isEmpty, "another radar's is not this one's to change")
    // a flight and an aircraft never settle each other
    let f = RadarFlights.reconcile([theirs(A)], watches: [p], had: [], gone: [], unit: UNIT, now: now, secret: WatchList.randomBytes)!
    check(f.drop.isEmpty && f.add.count == 1 && run([craft(B)], f.add).drop.isEmpty, "the flights leave the aircraft alone, and they the flights")
}

@MainActor func aircraftFromTheRadar() async {
    let w = World("saved")
    w.main = UNIT
    await w.reporter.cameForward(); await w.reporter.look(unit: UNIT); await pass(20)
    w.radarHas([theirs(A)], aircraft: [craft(B), craft(UUID(uuidString: "00000000-0000-4000-8000-00000000000C")!, type: "A388")])
    await w.reporter.look(unit: nil); await pass(20)
    check(w.imports.count == 3 && w.lastWatches.isEmpty && (w.last["nears"] as? [Any])?.isEmpty == true, "a flight, an aircraft and a type come in, and nothing goes for it")
    check(w.imports.allSatisfy { w.reporter.addedOn($0) == "Added on Example" && w.reporter.showLine($0) == nil }, "all say where they were added, and none offers to be shown there")
    let onDisk = try! String(contentsOf: w.dir.appendingPathComponent("alerts.json"), encoding: .utf8)
    check(!onDisk.contains("N12345") && !onDisk.contains("a00001") && !onDisk.contains("A388"), "what is kept of them beside the list names none")
    func plane() -> Watch? { w.imports.first { $0.target.kind == .aircraft } }
    func type() -> Watch? { w.imports.first { $0.target.kind == .type } }

    // an older radar, or one that can't tell who is hidden: nothing said of them
    w.radarHas([theirs(A)]); await w.reporter.look(unit: nil)
    check(plane() != nil && type() != nil, "a radar that says nothing of aircraft takes none away")
    var early = type()!; early.moments = [.near]
    check(!w.reporter.asks(early), "with the alerts off nobody is asked to tell of a type")

    // told of on this phone, as asked
    w.reporter.turn(on: true, unit: UNIT); await pass(10)
    for one in [plane()!, type()!] { var x = one; x.moments = [.near]; check(w.tracker.edited(x), "") }
    await pass(20)
    let nears = w.last["nears"] as? [[String: Any]] ?? []
    check(w.lastWatches.isEmpty && Set(nears.compactMap { $0["own"] as? String }) == [B.uuidString, "00000000-0000-4000-8000-00000000000C"] && nears.allSatisfy { Set($0.keys) == ["id", "own", "secret"] },
          "asked for, they go by the radar's own ids, with nothing of what they are")
    check(w.reporter.line(plane()!) != nil && w.reporter.saved.sent?.marks.count == 2, "and are known to have gone")
    check(w.reporter.asks(type()!) && w.reporter.trackLine(hasRoute: true) == "Saved, with alerts, and shown on your radar"
          && w.reporter.trackLine(hasRoute: false) == "Saved, shown on your radar, with alerts while StratoScan is open", "a flight with no known route is promised no alert with the app closed")
    var mute = type()!; mute.alertsClosed = false
    check(!w.reporter.asks(mute), "nor is a type switched off for that")
    var closed = plane()!; closed.alertsClosed = false
    check(w.tracker.edited(closed), ""); await pass(20)
    check((w.last["nears"] as? [Any])?.count == 1, "turned off with the app closed, it goes no more")

    // taken off here with no signal, across a restart, with stale words from the radar
    w.answers = Array(repeating: .init(status: 0), count: 2)
    check(w.reporter.takeOff(plane()!, from: w.list), "")
    check(w.reporter.takeOff(w.imports.first { $0.target.kind == .flight }!, from: w.list), "")
    await pass(4)
    check(w.reporter.saved.radar?.gone == [A] && w.reporter.saved.radar?.planes?.gone == [B] && w.reporter.saved.listOwed, "a flight and an aircraft taken off: both owed to the radar")
    w.radarHas([theirs(A)], aircraft: [craft(B)]); await w.reporter.look(unit: nil)
    check(plane() == nil && w.imports.isEmpty, "an older word from the radar brings neither back")
    let w2 = World("saved", again: w)
    w2.main = UNIT
    await w2.reporter.cameForward(); await pass(20)
    check(w2.puts.count == 1 && Set(w2.lastGone ?? []) == [A.uuidString, B.uuidString] && !w2.reporter.saved.listOwed, "both go in one list, across a restart")
    w2.inherited = w2.sealTo
    w2.radarHas([theirs(A)], aircraft: [craft(B)]); await w2.reporter.look(unit: nil)
    check(w2.imports.isEmpty && w2.reporter.saved.radar?.planes?.gone == [B], "still there at the radar, they stay off here")
    w2.radarHas([]); await w2.reporter.look(unit: nil)
    check(w2.reporter.saved.radar?.gone == [] && w2.reporter.saved.radar?.planes?.gone == [B], "a radar that says nothing of aircraft hasn't said it is gone")
    w2.radarHas([], aircraft: []); await w2.reporter.look(unit: nil)
    check(w2.reporter.saved.radar?.planes?.gone == [], "once it has, that is forgotten")

    // the person's own of the same aircraft: one entry, and shown
    w2.radarHas([], aircraft: [craft(B)]); await w2.reporter.look(unit: nil)
    var asked = w2.imports[0]; asked.moments = [.near]
    check(w2.tracker.edited(asked), ""); await pass(10)
    guard case .added(let mine) = w2.list.add(target: .init(kind: .aircraft, hex: "a00001", reg: "N12345"), place: .init(kind: .radar), moments: [.near], groups: .shared, now: Clock.t) else { return check(false, "own") }
    w2.radarHas([], aircraft: [craft(B)]); await w2.reporter.look(unit: nil); await pass(20)
    check(w2.imports.isEmpty && w2.list.watches.map(\.id) == [mine.id] && w2.lastWatches.count == 1 && w2.lastWatches[0]["show"] as? Bool == true && w2.lastWatches[0]["moments"] as? [String] == ["near"]
          && (w2.last["nears"] as? [Any])?.isEmpty == true, "saved on both sides: one entry and one alert")
    w2.list.remove(mine.id)
    w2.radarHas([], aircraft: [craft(B)]); await w2.reporter.look(unit: nil); await pass(20)
    check(w2.imports.count == 1 && w2.imports[0].moments == [.near] && w2.lastWatches.isEmpty && (w2.last["nears"] as? [Any])?.count == 1, "theirs removed, the radar's is back with its alert")

    // only between this phone and its own radar
    guard case .added(let kept) = w2.list.add(target: .init(kind: .aircraft, hex: "a00002", reg: "N54321"), place: .init(kind: .radar), moments: [.near], groups: .shared, now: Clock.t) else { return check(false, "own") }
    await pass(20)
    check(w2.lastWatches.contains { ($0["target"] as? [String: Any])?["hex"] as? String == "a00002" }, "the phone's own aircraft goes to its main radar")
    w2.radarHas([theirs(A)], aircraft: [craft(B, hex: "a00003", reg: "N12347")], unit: UNIT2); await w2.reporter.look(unit: nil)
    check(!w2.imports.contains { $0.target.hex == "a00003" }, "what another radar sealed is never taken in")
    w2.held.shown = nil
    w2.paired = [UNIT]; w2.reporter.choicesChanged(); await pass(5)
    let sent = w2.puts.count
    w2.paired = [UNIT2]; w2.reporter.choicesChanged(); await pass(20)
    check(w2.imports.isEmpty && w2.list.watches.map(\.id) == [kept.id] && w2.reporter.saved.radar == nil, "unpaired: the aircraft saved at that radar go, the person's own stay")
    check(w2.puts.count == sent + 1 && w2.puts.last! == nil && w2.reporter.picking, "the list is taken back from it, and nothing goes to the other radar until the person chooses it")
}

@MainActor func testing() async {
    let w = World("testing")
    await w.ready()
    check(w.puts.count == 1 && w.lastWatches.isEmpty && w.last["test"] != nil, "a list with only a test is sent")
    w.flight(); await pass(10)
    check((w.last["test"] as? [String: Any])?["key"] as? String == w.reporter.saved.test?.key && w.puts.count == 2, "the test goes in every list until it is answered")
    let first = w.reporter.saved.test?.key
    w.reporter.testAgain()
    check(w.reporter.saved.test?.key == first, "one at a time")
    await pass(7_300)
    check(w.reporter.testState == .failed, "after two hours the radar didn't answer")
    w.flight("XXX124", number: "XX124"); await pass(10)
    check(w.last["test"] == nil, "and it is no longer asked")
    w.reporter.testAgain(); await pass(10)
    check(w.reporter.testState == .waiting && w.reporter.saved.test?.key != first && w.last["test"] != nil, "until asked again")
    let from = w.saved(w.list.watches[0].id)!
    check(w.reporter.line(from) == "Waiting for your radar", "")
}

setvbuf(stdout, nil, _IOLBF, 0)
Clock.f = Double(START); choosing()
Clock.f = Double(START); await opening()
Clock.f = Double(START); await off()
Clock.f = Double(START); await sending()
Clock.f = Double(START); await emptied()
Clock.f = Double(START); await takingBack()
Clock.f = Double(START); await unreadable()
Clock.f = Double(START); await reinstalled()
Clock.f = Double(START); await ownFile()
Clock.f = Double(START); await applyLater()
Clock.f = Double(START); await catchingUp()
Clock.f = Double(START); await testing()
Clock.f = Double(START); await showing()
reconciling()
reconcilingAircraft()
Clock.f = Double(START); await theCode(); await addedThere()
Clock.f = Double(START); await theQuestion()
Clock.f = Double(START); await unlistedAndPrivate()
Clock.f = Double(START); await fromTheRadar()
Clock.f = Double(START); await aircraftFromTheRadar()
print(failed == 0 ? "DONE" : "DONE with \(failed) failed")
exit(failed == 0 ? 0 : 1)
'''

with tempfile.TemporaryDirectory() as tmp:
    work = pathlib.Path(tmp)
    (work / "fakes.swift").write_text(FAKES)
    (work / "main.swift").write_text(MAIN)
    sources = [str(MODELS / n) for n in ("Watch.swift", "WatchRules.swift", "WatchFile.swift", "WatchList.swift", "NotableGroups.swift",
                                         "WatchMatch.swift", "FlightSearch.swift", "WatchTracker.swift", "WatchAlertList.swift")]
    sources += [str(SHARED / n) for n in ("Aircraft.swift", "Geo.swift", "LocationBox.swift", "WatchAlertBox.swift", "WatchAlertInbox.swift")]
    sources += [str(IOS / "StratoScan/Location/WatchListReporter.swift"), str(work / "fakes.swift"), str(work / "main.swift")]
    built = subprocess.run([swiftc, "-swift-version", "5", *sources, "-o", str(work / "run")], capture_output=True, text=True)
    check(built.returncode == 0, "it compiles for the Mac" + ("" if built.returncode == 0 else ": " + built.stderr[-4000:]))
    if built.returncode == 0:
        (work / "store").mkdir()
        try:
            ran = subprocess.run([str(work / "run"), str(ROOT / "shared/notable-groups.json"), str(work / "store")],
                                 capture_output=True, text=True, timeout=300)
            out, err = ran.stdout, ran.stderr
        except subprocess.TimeoutExpired as e:
            out, err = (e.stdout or b"").decode(), "timed out"
        lines = out.splitlines()
        check(bool(lines) and lines[-1].startswith("DONE"), "and runs to the end" + ("" if lines and lines[-1].startswith("DONE") else ": " + err[-1500:]))
        seen = 0
        for line in lines:
            if line.startswith(("ok   ", "FAIL ")):
                seen += 1
                if line[5:].strip() or line.startswith("FAIL "):
                    check(line.startswith("ok   "), line[5:])
        check(seen >= 110, "%d checks ran" % seen)

print("\n%d FAILED" % fails if fails else "\nall passed")
sys.exit(1 if fails else 0)
