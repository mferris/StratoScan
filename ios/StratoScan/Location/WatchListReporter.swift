import Combine
import CryptoKit
import Foundation

/// The person's flights and aircraft on their radar's screen (#168), and alerts about
/// their flights and aircraft while the app is closed (#159). Only when the
/// relay says this phone may. Showing is on for every flight and aircraft not made
/// private, once the person has said so for what was saved before (below);
/// alerting is off until they turn it on. Neither needs the other.
///
/// It keeps ONE radar, the phone's main one, supplied with a sealed copy of
/// the watch list (WatchAlertList, WatchAlertBox), and takes in what that
/// radar told of meanwhile. The relay between them can read neither. The
/// phone's first radar is the main one until the person chooses another. Once
/// it is unpaired with others still paired, nothing goes until they pick one:
/// another radar may be someone else's.
///
/// It also brings the flights and aircraft added at that radar's own screen into the list
/// here, and tells the radar of one the person takes off (#212, RadarFlights).
/// For that a phone that may use this always has a list at the relay, if only
/// an empty one.
///
/// What was saved before a radar became the main one is not that radar's yet:
/// the person is asked once for each (`question`), and until they answer its
/// list names only what was added at that radar itself.
///
/// A list goes when the person changes something; when a flight that is shown
/// is found or takes off; when something else changed by itself, once, as
/// the app leaves the screen; and when the app is opened and the last one is
/// 12 hours old. Never for a position alone. When the switch or all alerts go
/// off or notifications are refused, the next list asks for no alert, or with
/// nothing shown it is taken back, as it is when the radar is unpaired or
/// changed. Both are owed, across launches, until the relay has confirmed
/// them.
///
/// While the phone hasn't been unlocked since a restart, or the watch file
/// can't be read, nothing is sent, taken back or made anew: an unreadable
/// list is not an empty one. (What the person already asked to be taken back
/// still is, a newer build's file or not.) This class's own file from a newer
/// build is left alone too, and then nothing here happens at all.
///
/// The rest of the app comes in through `World`, so that all of this runs in
/// a test. Nothing about a flight, an aircraft or a key is ever logged.
@MainActor
final class WatchListReporter: ObservableObject {
    /// The relay's answer to a list sent or taken back; `status` is 0 when
    /// it never answered.
    struct Answer: Equatable {
        var status = 0
        var reason: String?
        var rev: Int?
    }
    /// What the relay holds for this phone.
    struct Held: Equatable {
        struct Missed: Equatable { var key: String; var at: Int; var blob: String }
        struct Shown: Equatable { var rev: Int; var blob: String }
        var status = 0
        var allowed = false
        var have = false
        var unit: String?
        var rev: Int?
        var collected: Int?
        var missed: [Missed] = []
        /// The flights added at the radar's screen, when they are news.
        var shown: Shown?
    }

    /// What the relay's list of this phone's radars says of one of them.
    enum Listing {
        case yes
        /// It lists one this phone never paired with.
        case stranger
        /// It doesn't list that one: unpaired at the radar.
        case gone
    }
    /// Whether what is saved may show on that radar's screen.
    struct Question: Equatable { var unit: String; var name: String? }

    struct World {
        var now: @MainActor () -> Int
        /// This phone's identity; throws while the keychain is locked.
        var identity: @MainActor () throws -> Curve25519.Signing.PrivateKey
        /// The radars paired on this phone; nothing when that can't be read.
        var paired: @MainActor () -> Set<String>?
        /// All alerts are on, and iOS allows notifications.
        var mayAlert: @MainActor () -> Bool
        /// That radar is told where the phone is.
        var sharesLocation: @MainActor (String) -> Bool
        /// Nothing when the relay did not answer.
        var vetted: @MainActor (String) async -> Listing?
        /// The radar's box key, checked against its id.
        var boxKey: @MainActor (String) async -> Curve25519.KeyAgreement.PublicKey?
        /// Leaves a list for a radar; nothing takes it back.
        var put: @MainActor ((unit: String, blob: String)?) async -> Answer
        /// `shown`: the last version read of the flights added at the radar;
        /// nothing when they are not asked for.
        var held: @MainActor (_ unit: String, _ ack: [String], _ shown: Int?) async -> Held
        /// The watch file as it is now.
        var watches: @MainActor () -> WatchFile.Loaded
        var store: WatchAlertStore
        var sleep: @MainActor (Double) async -> Void
        var random: @MainActor (ClosedRange<Double>) -> Double = { .random(in: $0) }
        /// Keeps the app running for a send; call what it returns when done.
        var stayAwake: @MainActor () -> (@MainActor () -> Void) = { {} }
        /// The keys of the watch alerts lying in Notification Center: a
        /// backstop, should one of them not have been recorded.
        var delivered: @MainActor () async -> [String] = { [] }
        /// The app's list of airports, for the city a flight is going to.
        var airports: @MainActor () -> Data? = { nil }
        /// The radar that becomes the main one when there has been none:
        /// paired here, the one the map reads.
        var mainRadar: @MainActor () -> String? = { nil }
        /// What this phone calls a radar.
        var radarName: @MainActor (String) -> String? = { _ in nil }
        /// The key from that radar's pairing code, if this phone read one.
        var pairKey: @MainActor (String) -> Data? = { _ in nil }
        /// The relay no longer lists the main radar: the paired radars are
        /// brought in line with its list.
        var unlisted: @MainActor () async -> Void = {}
    }

    // ---- its numbers ------------------------------------------------------------

    static let personWaitS = 2.0
    static let leavingWaitS = 0.0...10.0
    static let renewAfterS = 43_200
    /// The relay takes a list at most every 5 s.
    static let gapS = 6
    static let testLifeS = 7_200
    /// Tries while the app runs. After those: the next launch, return to the
    /// front, network, background refresh or location update.
    static let retryS: [Double] = [5, 15, 60, 300]
    /// By then the relay has deleted any list by itself.
    static let owedMostS = 8 * 86_400
    static let holdTrackerS = 5.0
    /// Older news than this gets no banner when the app is opened.
    static let bannerMostS = 600
    /// A route that arrives by itself for a flight just added is still part
    /// of adding it.
    static let justAddedS = 120
    static let ackMost = 20
    /// While the list is on screen the relay is asked this often.
    static let lookEveryS = 60.0
    /// Opened with no answer from the relay (the phone is often not on the
    /// network yet), it is asked again after these.
    static let againS = [2.0, 5, 10]
    /// The radar's clock may be this far ahead.
    static let shownAheadS = 600

    /// Beside the watch file, out of backups with it. No flight is named: a
    /// watch by its id, with a digest that tells whether it changed. Anything
    /// added to it later must be optional, or `v` goes up: a file that does
    /// not decode is taken for a damaged one.
    struct Saved: Codable, Equatable {
        struct Withdrawal: Codable, Equatable { var since: Int; var unit: String? }
        struct Sent: Codable, Equatable {
            var at: Int
            var rev: Int
            var marks: [String: String]
            var collected = false
            /// Of the flights shown, by the watch's id, what was known of
            /// each one's aircraft (WatchAlertList.found).
            var found: [String: String]?
            /// The flights and aircraft taken off here that it told of.
            var gone: [UUID]?
        }
        /// What was added at the main radar's screen, by its own ids.
        struct Radar: Codable, Equatable {
            var unit: String
            /// When what was last read was sealed, in milliseconds, and the
            /// relay's version of it; 0 asks for it again.
            var at = 0
            var rev = 0
            /// RadarFlights.Outcome.
            var had: [UUID] = []
            var gone: [UUID] = []
            var stood: [RadarFlights.Stood] = []
            /// The same of the aircraft and types.
            var planes: Planes?

            struct Planes: Codable, Equatable {
                var had: [UUID] = []
                var gone: [UUID] = []
                var stood: [RadarFlights.Stood] = []
            }
            var allGone: [UUID] { gone + (planes?.gone ?? []) }
            /// The radar's last word was that it doesn't accept this phone
            /// until it has scanned its pairing code: the list it said so of.
            var scan: Int?
            /// The last list made before that code was read, if it was.
            var read: Int?
        }
        struct Test: Codable, Equatable { var key: String; var at: Int }
        var v = 1
        /// The person's switch.
        var on = false
        /// The phone's main radar.
        var unit: String?
        /// The main radar went and others are still paired: the person is to
        /// pick one.
        var pick: Bool?
        /// The radar is kept supplied with a list: for alerts, to show
        /// flights, or both.
        var running = false
        /// While running: the list asks for alerts too. Nothing means yes, as
        /// it always did before flights were shown.
        var alerting: Bool?
        /// A new key is to be made before the next list.
        var rekey = false
        /// The highest time a list was signed with.
        var lastAt = 0
        var listOwed = false
        var withdrawal: Withdrawal?
        var sent: Sent?
        /// The test asked for and not answered yet.
        var test: Test?
        /// A test has come back from this radar.
        var worked = false
        /// The relay's last word on whether this phone may use it.
        var allowed = false
        /// The file was damaged, so all this went off by itself: said in
        /// Settings until read, or until it is turned on again.
        var lost: Bool?
        var radar: Radar?
        /// The paired radars for which it is settled whether what was saved
        /// shows there. Nothing: a file from before this was asked.
        var answered: [String]? = []
    }

    enum TestState: Equatable { case none, waiting, worked, failed }

    @Published private(set) var saved = Saved()
    /// Something owed did not go through at the last try.
    @Published private(set) var trying = false
    /// The relay lists a radar this phone never paired with, or not this one.
    @Published private(set) var notVetted = false
    /// Not answered yet for the main radar; what is saved waits for it.
    @Published private var asking: Question?
    /// The answer couldn't be saved: asked again when the app next comes forward.
    @Published private var putOff = false
    /// Which watches were left out of the last list for its size.
    private var leftOut: Set<UUID> = []

    private let world: World
    private let file: URL
    private var keys: WatchAlertKeys { .init(store: world.store) }
    private var inbox: WatchAlertInbox { .init(store: world.store) }
    /// The saved state has been read. Until then nothing happens at all.
    private var ready = false
    private weak var tracker: WatchTracker?
    /// Counts what must be in the next list, and each time this is switched
    /// on or off: a send that one of them overtook settles nothing.
    private var changes = 0
    private var turns = 0
    private var writes = 0
    private var lastWriteAt = 0
    private var working = false
    private var again = false
    private(set) var worker: Task<Void, Never>?
    private(set) var soon: Task<Void, Never>?
    private var retry: Task<Void, Never>?
    private var failures = 0
    private var catching = false
    private var askingAgain: Task<Void, Never>?
    private var inFront = false
    private var askedAt = 0
    /// What was told has been collected since the app came to the front.
    private var caughtUp = false
    private var holds = 0
    /// When the relay was last asked, in this run of the app, whether flights
    /// may be shown.
    private var asked: Int?

    init(directory: URL = WatchFile.defaultDirectory(), world: World) {
        file = directory.appendingPathComponent("alerts.json")
        self.world = world
    }

    // ---- what is kept -----------------------------------------------------------

    private enum Read { case state(Saved), none, unreadable, newer, corrupt }
    private struct Header: Decodable { var v: Int }

    private func read() -> Read {
        guard FileManager.default.fileExists(atPath: file.path) else { return .none }
        guard let data = try? Data(contentsOf: file) else { return .unreadable }
        guard let header = try? JSONDecoder().decode(Header.self, from: data), header.v >= 1 else { return .corrupt }
        if header.v > 1 { return .newer }
        guard let state = try? JSONDecoder().decode(Saved.self, from: data) else { return .corrupt }
        return .state(state)
    }

    /// A copy of a damaged file, the last one only. The file itself stays
    /// until the new state takes its place, so that nothing is forgotten when
    /// that can't be written.
    private func setAside() {
        let to = file.deletingLastPathComponent().appendingPathComponent("alerts.corrupt.json")
        try? FileManager.default.removeItem(at: to)
        try? FileManager.default.copyItem(at: file, to: to)
    }

    /// False when it was not saved: the state is then as it was.
    @discardableResult
    private func change(_ how: (inout Saved) -> Void) -> Bool {
        var next = saved
        how(&next)
        guard next != saved else { return true }
        let dir = file.deletingLastPathComponent()
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.sortedKeys]
        do {
            try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
            var out = dir
            var values = URLResourceValues()
            values.isExcludedFromBackup = true
            try? out.setResourceValues(values)
            try encoder.encode(next).write(to: file, options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])
        } catch { return false }
        saved = next
        review()
        return true
    }

    /// Reads the state, once it can be. Keys and opened alerts with no state
    /// beside them are an earlier installation's: iOS keeps the keychain when
    /// an app is deleted. They go, and any list it left is taken back.
    ///
    /// A newer build's file is not ours to act on: nothing is sent, deleted
    /// or written. A damaged one says nothing about what the relay holds, so
    /// the list is taken back and the person is told that this went off. The
    /// opened alerts stay, and the key opens what is on its way for a day.
    @discardableResult
    func load() -> Bool {
        if ready { return true }
        switch read() {
        case .unreadable, .newer: return false
        case .corrupt:
            let current = keys.current()
            guard current != .unavailable else { return false }
            var had = false
            if case .kept = current { had = true }
            setAside()
            // Which radar was the main one is lost too, or that one was to be picked: the person says.
            let any = world.paired()?.isEmpty == false
            guard change({
                $0.withdrawal = .init(since: world.now(), unit: nil)
                $0.lost = had ? true : nil
                $0.pick = any ? true : nil
            }) else { return false }
            _ = keys.retire(now: world.now())
        case .state(let state):
            saved = state
            // Sharing, or alerts, were already on for that radar: they go on.
            if state.answered == nil { saved.answered = state.running || state.on ? [state.unit].compactMap { $0 } : [] }
        case .none:
            let current = keys.current()
            guard current != .unavailable, let pairs = keys.forOpening(now: 0), let opened = inbox.records() else {
                // No right to the keychain group at all, or locked: a phone
                // that never used this has nothing to do either way.
                return false
            }
            if !pairs.isEmpty || !opened.isEmpty {
                guard change({ $0.withdrawal = .init(since: world.now(), unit: nil) }) else { return false }
                _ = keys.removeAll()
                _ = inbox.removeAll()
            }
        }
        ready = true
        return true
    }

    // ---- when ---------------------------------------------------------------------

    /// At launch, in the background too, and whenever iOS runs the app: the
    /// network is back, the phone moved, a background refresh.
    func woken() {
        guard load() else { return }
        tidy()
        settle()
        failures = 0
        kick()
    }

    /// The key before goes after a day and an opened alert after seven at
    /// most, on or off.
    private func tidy() {
        keys.forgetOld(now: world.now())
        inbox.prune(now: world.now())
    }

    /// The person's choices, iOS's permission or the paired radars changed.
    func choicesChanged() {
        guard load() else { return }
        settle()
        listChanged(.person)
        kick()
    }

    /// The app is at the front. What the radar told of is taken in first,
    /// then anything owed goes, and a list twelve hours old is renewed.
    func cameForward() async {
        inFront = true
        guard load() else { release(); return }
        putOff = false
        tidy()
        settle()
        stoodLeft(by: .itself)
        guard saved.running || owes else {
            // opened while it was on, and not taken in yet
            tellTracker()
            release()
            kick()
            await mayShow()
            return
        }
        if alerting, !caughtUp { holdTracker() }
        await catchUp()
        release()
        if !caughtUp, inFront { askAgain() }
        guard saved.running else { return await mayShow() }
        if case .none = keys.current(), !saved.rekey { owe() }         // the key is lost: another, and the list again
        // or it was sent before the app could show the radar's own flights: it has no `gone`
        if let sent = saved.sent, sent.gone == nil || world.now() - sent.at >= Self.renewAfterS { owe() }
        failures = 0
        kick()
    }

    private func askAgain() {
        askingAgain?.cancel()
        askingAgain = Task { [weak self] in
            for s in Self.againS {
                await self?.world.sleep(s)
                guard let self, !Task.isCancelled, !self.caughtUp, self.saved.running, self.saved.allowed else { return }
                await self.catchUp()
            }
        }
    }

    /// The app has left the screen: what changed by itself goes now, a few
    /// seconds later or sooner, so that the moment of it says nothing.
    func leftScreen() async {
        caughtUp = false
        inFront = false
        askingAgain?.cancel()
        guard load() else { return }
        settle()
        if alerting { tracker?.held = true }
        let done = world.stayAwake()
        defer { done() }
        if saved.running, !saved.listOwed, needsList() {
            await world.sleep(world.random(Self.leavingWaitS))
            guard saved.running else { return }
            owe()
        }
        kick()
        await worker?.value
    }

    /// The list was saved.
    func listChanged(_ by: WatchList.By) {
        guard ready else { return }
        review()
        stoodLeft(by: by)
        // a flight of the person's own may be the radar's too, or no longer
        if by == .person, saved.radar != nil { change { $0.radar?.rev = 0 } }
        var first = false
        if !saved.running {
            settle()        // the first flight to show
            guard saved.running else { Task { await mayShow() }; return }
            first = true
        }
        // One that can't be sent now is owed already, and tried again in its
        // own time. What the person changes while a list is on its way always
        // makes another: put back as it was before, it looks like what the
        // relay last confirmed, and is not what it is getting.
        guard first || by == .person || justAdded() || (!saved.listOwed && justFound()),
              needsList() || (by == .person && working) else { return }
        owe()
        soon?.cancel()
        soon = Task { [weak self] in
            await self?.world.sleep(Self.personWaitS)
            guard !Task.isCancelled else { return }
            self?.kick()
        }
    }

    /// Something is owed that the app may be ended before sending.
    var owes: Bool { saved.withdrawal != nil || (saved.running && saved.listOwed) }

    // ---- the switch -----------------------------------------------------------------

    /// Settings: on, for this radar, or off.
    func turn(on: Bool, unit: String?) {
        guard load() else { return }
        if !on {
            change { $0.on = false }
        } else if let unit, world.paired()?.contains(unit) == true {
            if saved.on, saved.unit == unit { return }
            if saved.running, saved.unit != unit {
                // another radar: the first one's list is taken back
                stop()
            }
            change { $0.on = true; $0.unit = unit; $0.pick = nil; $0.lost = nil }
        }
        settle()
        failures = 0
        kick()
    }

    /// A radar chosen while alerts are off: flights are shown there from now
    /// on.
    func choose(_ unit: String) {
        guard ready, !saved.on, saved.unit != unit, world.paired()?.contains(unit) == true else { return }
        if saved.running { stop() }
        change { $0.unit = unit; $0.pick = nil }
        settle()
        failures = 0
        kick()
    }

    /// Read in Settings: that a damaged file turned it off.
    func lostRead() {
        guard ready else { return }
        change { $0.lost = nil }
    }

    /// Asks the radar for a test alert.
    func testAgain() {
        guard ready, alerting, testState != .waiting else { return }
        newTest()
        failures = 0
        kick()
    }

    private func newTest() {
        let key = SymmetricKey(size: .bits128).withUnsafeBytes { Data($0) }.base64urlString
        change { $0.test = .init(key: key, at: world.now()); $0.worked = false }
        owe()
    }

    var testState: TestState {
        if saved.worked { return .worked }
        guard let test = saved.test else { return .none }
        return pending(test) ? .waiting : .failed
    }
    private func pending(_ test: Saved.Test) -> Bool { world.now() - test.at < Self.testLifeS }

    /// Brings `running` in line with the switch and all it depends on.
    private func settle() {
        guard ready else { return }
        if let unit = saved.unit, let paired = world.paired(), !paired.contains(unit) {
            // Unpaired, here or at the radar: neither alerts nor flights
            // move to another by themselves.
            if saved.running { stop() }
            _ = keys.removeAll()
            change { $0.on = false; $0.unit = nil; $0.pick = true }
        }
        // one unpaired is asked about again, should it be paired again
        if let paired = world.paired() { change { $0.answered?.removeAll { !paired.contains($0) } } }
        chooseFirst()
        dropOthers()
        review()
        let alerts = saved.on && saved.unit != nil && world.mayAlert()
        guard alerts || shows() else {
            if saved.running { stop() }
            return
        }
        guard saved.running else { return start(alerts: alerts) }
        guard alerts != alerting else { return }
        // the radar goes on having a list, with other things asked of it
        change {
            $0.alerting = alerts
            if !alerts { $0.test = nil; $0.worked = false }
        }
        if alerts { newTest() } else { tracker?.held = false; owe() }
    }

    /// With no main radar yet, the one there is becomes it, whether or not
    /// there is anything to send: so it is known which one it was when it
    /// goes. With none paired there is nothing to pick from, and the next one
    /// paired is the first again.
    private func chooseFirst() {
        guard saved.unit == nil, let paired = world.paired() else { return }
        if paired.isEmpty {
            change { $0.pick = nil }
        } else if saved.pick != true, let main = world.mainRadar(), paired.contains(main) {
            change { $0.unit = main }
        }
    }

    /// The next radar paired becomes the main one.
    var wouldBeMain: Bool { saved.unit == nil && (world.paired() ?? []).isEmpty }

    // ---- what was saved before, and a new main radar ---------------------------------

    /// To be asked now, when no other question is up.
    var question: Question? { putOff ? nil : asking }

    private func answered(_ unit: String) -> Bool { saved.answered?.contains(unit) == true }
    /// The person's own flights and aircraft: what that radar doesn't know of.
    private static func isOwn(_ w: Watch) -> Bool { w.fromRadar == nil && (w.target.kind == .flight || w.target.kind == .aircraft) }
    /// Something the person saved would show there, and they haven't said it may.
    private func waits(_ watches: [Watch], for unit: String) -> Bool {
        !answered(unit) && watches.contains { Self.isOwn($0) && $0.showOnRadar }
    }

    /// Whether there is something to ask. With nothing saved there is not, nor
    /// later: what is added from now on has its switch in sight. Nor with
    /// alerts on and everything private: turning them on said that it may go.
    private func review() {
        guard ready, offered, let unit = saved.unit, !answered(unit), let watches = watches() else {
            if asking != nil { asking = nil }
            return
        }
        let waiting = waits(watches, for: unit)
        let now = waiting ? Question(unit: unit, name: world.radarName(unit)) : nil
        if asking != now { asking = now }
        if !waiting, alerting || !watches.contains(where: Self.isOwn) { settled(unit) }
    }
    @discardableResult
    private func settled(_ unit: String) -> Bool {
        answered(unit) || change { $0.answered = ($0.answered ?? []) + [unit] }
    }

    /// The person's answer for that radar. No: what is saved now is made
    /// private; what they add later has its own switch.
    func answer(show: Bool, for unit: String) {
        guard ready, saved.unit == unit, !answered(unit) else { return }
        guard show || tracker?.keepPrivate() == true, settled(unit) else { putOff = true; return }
        guard saved.running, needsList() else { return }
        owe()
        failures = 0
        kick()
    }

    /// What was added at a radar that isn't the main one, or no longer.
    private func dropOthers() {
        if let r = saved.radar, r.unit != saved.unit { change { $0.radar = nil } }
        guard world.paired() != nil, let watches = watches() else { return }
        let others = watches.filter { $0.fromRadar != nil && $0.fromRadar?.unit != saved.unit }.map(\.id)
        if !others.isEmpty { _ = tracker?.adopt(add: [], drop: Set(others)) }
    }

    /// The list asks for alerts with the app closed.
    var alerting: Bool { saved.running && saved.alerting != false }

    /// The radar is kept supplied with a list whether or not there is a
    /// flight to show: what is added at its own screen comes back only to a
    /// phone it has one from. A list that can't be read now starts nothing.
    private func shows() -> Bool {
        if saved.running, !alerting { return true }
        guard saved.allowed, let unit = saved.unit, world.paired()?.contains(unit) == true else { return false }
        return watches() != nil
    }
    private func hasShown() -> Bool { watches()?.contains { WatchAlertList.shown($0, now: world.now()) } ?? false }

    /// With a flight to show and no yes from the relay yet, it is asked, at
    /// most once in 12 hours while the app runs. It is told the phone and the
    /// radar, and nothing of the flight.
    private func mayShow() async {
        guard ready, !saved.running, !saved.allowed, asked.map({ world.now() - $0 >= Self.renewAfterS }) ?? true,
              let unit = saved.unit ?? world.mainRadar(), world.paired()?.contains(unit) == true, hasShown() else { return }
        asked = world.now()
        let held = await world.held(unit, [], nil)
        guard held.status == 200, held.allowed, !saved.running else {
            if held.status == 0 { asked = nil }
            return
        }
        change { $0.allowed = true }
        settle()
        kick()
    }

    private func start(alerts: Bool) {
        turns += 1
        change {
            $0.running = true
            $0.alerting = alerts
            $0.rekey = true
            $0.sent = nil
            // back on for the same radar: the new list takes the old one's place
            if $0.withdrawal?.unit == $0.unit { $0.withdrawal = nil }
        }
        // the test belongs to alerts: a flight only shown sends none
        if alerts { newTest() } else { owe() }
    }

    private func stop() {
        turns += 1
        let unit = saved.unit, now = world.now()
        change {
            $0.running = false
            $0.listOwed = false
            $0.sent = nil
            $0.test = nil
            $0.worked = false
            $0.withdrawal = .init(since: now, unit: unit)
        }
        _ = keys.retire(now: now)
        tracker?.held = false
    }

    private func owe() {
        changes += 1
        change { $0.listOwed = true }
    }

    // ---- what goes -------------------------------------------------------------------

    /// The watches as they are in the file, or nothing when that can't be
    /// told now: an unreadable list is never taken for an empty one.
    private func watches() -> [Watch]? {
        let loaded = world.watches()
        return loaded.readOnly || loaded.retry || loaded.movedAside ? nil : loaded.watches
    }

    private func made() -> WatchAlertList.Made? {
        guard let unit = saved.unit, var watches = watches() else { return nil }
        if waits(watches, for: unit) { watches.removeAll { $0.fromRadar == nil } }
        return WatchAlertList.make(watches, sharesLocation: world.sharesLocation(unit), now: world.now(), alerting: alerting)
    }

    /// The radar's own that the person took off here, until it has done so.
    private var gone: [UUID] { saved.radar.map { $0.unit == saved.unit ? $0.allGone : [] } ?? [] }

    /// What would go is not what the relay has. The last flight landing makes
    /// an empty list, sent like any other so that it says nothing.
    private func needsList() -> Bool {
        if !Set(gone).isSubset(of: saved.sent?.gone ?? []) { return true }
        guard var made = made() else { return false }
        made.leave(leftOut)
        return made.marks != (saved.sent?.marks ?? [:])
    }

    /// A flight added a moment ago has just got the route it was waiting for.
    private func justAdded() -> Bool {
        guard let made = made(), let watches = watches() else { return false }
        let new = Set(watches.filter { world.now() - $0.created <= Self.justAddedS && $0.matched?.hex == nil }.map(\.id))
        return made.entries.contains { new.contains($0.id) && saved.sent?.marks[$0.id.uuidString] == nil }
    }

    /// A flight is newly shown, has an aircraft (or another, or none after
    /// all), or has taken off, and the radar was not told. Once for each, so
    /// someone beside the radar sees it appear.
    private func justFound() -> Bool {
        guard let made = made() else { return false }
        let sent = saved.sent?.found ?? [:]
        return made.entries.contains { $0.show == true && !leftOut.contains($0.id) && sent[$0.id.uuidString] != WatchAlertList.found($0) }
    }

    // ---- sending -----------------------------------------------------------------------

    /// One thing at a time, so a list and its withdrawal keep their order.
    /// What changes meanwhile causes one more round.
    private func kick() {
        guard ready, owes else { return }
        if working { again = true; return }
        retry?.cancel()
        retry = nil
        working = true
        let done = world.stayAwake()
        worker = Task { [weak self] in
            var ok = true
            repeat {
                self?.again = false
                ok = await self?.attempt() ?? true
            } while self?.again == true
            guard let self else { return done() }
            working = false
            trying = !ok && owes
            if ok { failures = 0 } else { tryLater() }
            done()
        }
    }

    private func tryLater() {
        guard owes, failures < 100 else { return }
        let wait = Self.retryS[min(failures, Self.retryS.count - 1)]
        failures += 1
        retry = Task { [weak self] in
            await self?.world.sleep(wait)
            guard !Task.isCancelled else { return }
            self?.kick()
        }
    }

    /// False when it is worth trying again soon.
    private func attempt() async -> Bool {
        if let owed = saved.withdrawal {
            if saved.running, saved.unit == owed.unit || world.now() - owed.since > Self.owedMostS {
                change { $0.withdrawal = nil }
            } else if world.now() - owed.since > Self.owedMostS {
                change { $0.withdrawal = nil }
            } else {
                // Any answer but yes leaves it owed: the relay may be busy
                // (429), or have seen this very request (409).
                let answer = await world.put(nil)
                guard answer.status == 200 else { return answer.status == 404 }
                writes += 1
                // back on, or asked for again, while it was on its way?
                if saved.withdrawal == owed { change { $0.withdrawal = nil } }
                // gone from the relay whatever happened here meanwhile
                if saved.running { owe() }
            }
        }
        guard saved.running, saved.listOwed, let unit = saved.unit else { return true }
        // Locked, or a list that can't be read: nothing, until it can.
        guard watches() != nil, let identity = try? world.identity() else { return true }
        let turn = turns
        guard makeKeys(unit) else { return true }
        guard let listing = await world.vetted(unit) else { return false }
        if notVetted != (listing == .stranger) { notVetted = listing == .stranger }
        if listing == .gone { await world.unlisted() }
        guard listing == .yes else { return true }
        guard let box = await world.boxKey(unit) else { return false }
        let gap = Self.gapS - (world.now() - lastWriteAt)
        if gap > 0, gap <= Self.gapS { await world.sleep(Double(gap)) }
        guard turn == turns, saved.running, let made = made(), case .kept(let kept) = keys.current(), let pair = kept.pair else { return true }

        // Always later than the last, so the radar never takes an older list
        // for a newer. A clock that was far ahead then is not followed: the
        // radar refused that list.
        let now = world.now()
        let at = saved.lastAt > now + 600 ? now : max(now, saved.lastAt + 1)
        guard change({ $0.lastAt = at }) else { return true }
        let version = changes
        let test = saved.test.flatMap { !saved.worked && pending($0) ? WatchAlertBox.List.Test(key: $0.key, at: $0.at) : nil }
        var going = made
        let phone = identity.publicKey.rawRepresentation.base64urlString
        let proof = world.pairKey(unit).map { WatchAlertBox.proof(key: $0, unit: unit, phone: phone) } ?? ""
        let gone = Array(gone.suffix(WatchAlertBox.goneMost))
        var blob: String?
        while blob == nil {
            do {
                blob = try WatchAlertBox.seal(.init(at: at, alert: pair.to, test: test, watches: going.entries, gone: gone, nears: going.nears, proof: proof), unit: unit, to: box, signedBy: identity)
            } catch WatchAlertBox.Failure.tooLong where going.shorten() {
            } catch { return true }
        }
        leftOut = Set(made.entries.map(\.id) + made.nears.map(\.id)).subtracting(going.entries.map(\.id) + going.nears.map(\.id))
        let answer = await world.put((unit, blob ?? ""))
        writes += 1
        lastWriteAt = world.now()
        guard turn == turns else { return true }
        switch answer.status {
        case 200:
            change {
                $0.sent = .init(at: at, rev: answer.rev ?? 0, marks: going.marks,
                                found: Dictionary(going.entries.filter { $0.show == true }.map { ($0.id.uuidString, WatchAlertList.found($0)) },
                                                  uniquingKeysWith: { a, _ in a }), gone: gone)
                $0.allowed = true
                if version == changes { $0.listOwed = false }
            }
            if version == changes, justFound() { owe() }        // found while this one was on its way
            if saved.listOwed { again = true }
            return true
        case 404:
            change { $0.allowed = false }       // switched off at the relay; the list stays owed
            return true
        case 403:
            if answer.reason == "not_allowed" { change { $0.allowed = false } }
            return true
        default:
            return false
        }
    }

    /// The key is made only when it is asked for or the keychain says there
    /// is none, never because it could not be read.
    private func makeKeys(_ unit: String) -> Bool {
        var need = saved.rekey
        switch keys.current() {
        case .unavailable: return false
        case .none: need = true
        case .kept(let kept): if kept.unit != unit { need = true }
        }
        guard need else { return true }
        return keys.rotate(unit: unit, now: world.now()) && change { $0.rekey = false }
    }

    // ---- what the radar told of ----------------------------------------------------------

    /// From WatchesHost, right after the tracker has the list and before its
    /// first tick.
    func attach(_ tracker: WatchTracker) {
        guard self.tracker !== tracker else { return }
        self.tracker = tracker
        tracker.awayRead = { [weak self] keys in keys.forEach { self?.inbox.change($0) { $0.listed = false } } }
        guard load() else { return }
        tellTracker()
        if alerting, !caughtUp { holdTracker() }
    }

    /// Everything opened and not used yet, and the keys of all the rest.
    private func tellTracker() {
        guard let records = inbox.records(), !records.isEmpty else { return }
        for r in records { noteTest(r) }
        guard let tracker else { return }
        // what an earlier run took in is only not to be told again
        let new = records.filter { !$0.applied || $0.listed }
        tracker.tell(records.filter { $0.applied && !$0.listed }.map(\.key))
        pass(new.map { ($0, $0.listed ? .quietly : .told) }, to: tracker)
    }

    private func pass(_ records: [(WatchAlertInbox.Record, WatchTracker.Telling)], to tracker: WatchTracker) {
        var arrivals: [(WatchTracker.Arrival, WatchTracker.Telling)] = []
        for (r, how) in records {
            if let a = arrival(r) { arrivals.append((a, how)) } else { inbox.change(r.key) { $0.applied = true } }
        }
        for key in tracker.take(arrivals) { inbox.change(key) { $0.applied = true } }
    }

    private func arrival(_ r: WatchAlertInbox.Record) -> WatchTracker.Arrival? {
        let a = r.alert
        guard let id = a.id, let hex = a.hex, let moment = Watch.Moment(rawValue: a.moment.rawValue) else { return nil }
        return .init(alert: .init(key: r.key, watch: id, moment: moment, at: a.at, hex: hex, reg: a.reg, callsign: a.callsign,
                                  certain: a.certain, timeEstimated: a.timeEstimated, etaS: a.etaS),
                     text: WatchAlertBox.words(a, now: world.now(), airports: a.destination == nil ? nil : world.airports()), name: a.name ?? "", origin: a.origin, destination: a.destination)
    }

    /// A test alert came back, and it is the one asked for.
    private func noteTest(_ r: WatchAlertInbox.Record) {
        guard r.alert.moment == .test, r.key == saved.test?.key, !saved.worked else { return }
        change { $0.worked = true }
    }

    /// One question to the relay: these have been opened, and what else is
    /// there? What it gives is opened, recorded and passed on, and then
    /// acknowledged in turn. An alert may be in it while its push is still
    /// on the way, so everything goes by its key.
    private func catchUp() async {
        guard !catching, let unit = saved.unit else { return }
        catching = true
        askedAt = world.now()
        defer { catching = false }
        tellTracker()
        tracker?.tell(await world.delivered())
        var useless: [String] = []
        let turn = turns
        for _ in 0..<6 {
            guard let records = inbox.records() else { return }
            let ack = Array((useless + records.filter { !$0.acked }.map(\.key)).prefix(Self.ackMost))
            let before = writes
            let held = await world.held(unit, ack, saved.radar?.rev ?? 0)
            guard turn == turns else { return }
            if held.status == 404 { change { $0.allowed = false }; return }
            guard held.status == 200 else { return }
            for key in ack { inbox.change(key) { $0.acked = true } }
            useless.removeAll { ack.contains($0) }
            change { $0.allowed = held.allowed }
            if before == writes, !working { compare(held) }
            if held.allowed, let shown = held.shown { takeIn(shown, from: unit) }
            var new: [(WatchAlertInbox.Record, WatchTracker.Telling)] = []
            for m in held.missed where inbox.record(m.key) == nil {
                let now = world.now()
                switch inbox.receive(blob: m.blob, key: m.key, now: now, within: WatchAlertBox.missedAgeS, listed: true) {
                case .opened(let alert):
                    let r = inbox.record(m.key) ?? .init(key: m.key, openedAt: now, alert: alert)
                    noteTest(r)
                    let fresh = tracker != nil && now - alert.at <= Self.bannerMostS
                    if fresh { inbox.change(m.key) { $0.listed = false } }
                    new.append((r, fresh ? .banner : .quietly))
                case .again: break
                case .refused: useless.append(m.key)
                case .unavailable: return
                }
            }
            if let tracker { pass(new, to: tracker) }
            caughtUp = true
            if held.missed.isEmpty, useless.isEmpty, !(inbox.records() ?? []).contains(where: { !$0.acked }) { return }
        }
    }

    /// The relay's copy against the one it confirmed.
    private func compare(_ held: Held) {
        guard let sent = saved.sent, !saved.listOwed else { return }
        if held.have, held.unit == saved.unit, held.rev == sent.rev {
            if sent.collected != (held.collected != nil) { change { $0.sent?.collected = held.collected != nil } }
        } else {
            owe()       // lost there, or another took its place
        }
    }

    // ---- the flights and aircraft added at the radar's screen (#212) ------------------------

    /// One of the person's own that stood for one of these is gone: by whose
    /// hand decides whether the radar's comes in (RadarFlights.Stood).
    private func stoodLeft(by: WatchList.By) {
        guard let radar = saved.radar, !(radar.stood + (radar.planes?.stood ?? [])).isEmpty, let watches = watches() else { return }
        func settled(_ stood: inout [RadarFlights.Stood], _ had: inout [UUID]) {
            let left = stood.filter { s in s.own.map { own in !watches.contains { $0.id == own } } ?? false }.map(\.id)
            if by == .person {
                for i in stood.indices where left.contains(stood[i].id) { stood[i].own = nil }
            } else {
                stood.removeAll { left.contains($0.id) }
                had += left
            }
        }
        change {
            guard var r = $0.radar else { return }
            settled(&r.stood, &r.had)
            if var p = r.planes { settled(&p.stood, &p.had); r.planes = p }
            $0.radar = r
        }
    }

    /// Nothing is dropped but by what the radar itself sealed. What can't be
    /// read or saved now is asked for again; what is no good, or older than
    /// the last, is not.
    private func takeIn(_ got: Held.Shown, from unit: String) {
        guard let pairs = keys.forOpening(now: world.now()), let phone = try? world.identity().publicKey.rawRepresentation.base64urlString,
              let watches = watches() else { return }
        var radar = saved.radar.flatMap { $0.unit == unit ? $0 : nil } ?? .init(unit: unit)
        radar.rev = got.rev
        let came = pairs.lazy.compactMap(\.pair).compactMap({ WatchAlertBox.openShown(got.blob, unit: unit, phone: phone, with: $0) }).first
            .flatMap { $0.at >= radar.at && $0.at <= (world.now() + Self.shownAheadS) * 1_000 ? $0 : nil }
        if let shown = came, let refused = shown.scan {
            // It says nothing of its flights: those here stay as they are.
            radar.at = shown.at
            radar.scan = refused
        } else if let shown = came {
            guard let out = RadarFlights.reconcile(shown.flights, watches: watches, had: radar.had, gone: radar.gone, stood: radar.stood, unit: unit, now: world.now(),
                                                   secret: WatchList.randomBytes) else { return }
            // Nothing said of the aircraft (an older radar, or one that can't
            // tell who is hidden just now): they stay as they are.
            var planes = RadarFlights.Outcome()
            if let said = shown.aircraft {
                let was = radar.planes ?? .init()
                guard let got = RadarFlights.reconcile(said, watches: watches, had: was.had, gone: was.gone, stood: was.stood, unit: unit, now: world.now(),
                                                       secret: WatchList.randomBytes) else { return }
                planes = got
                radar.planes = .init(had: got.had, gone: got.gone, stood: got.stood)
            }
            let tell = out.tell.merging(planes.tell) { a, _ in a }
            // What is new since the radar was last heard of; the first time, or the first
            // since it took this phone's code, all of it is old.
            let news = radar.at == 0 || radar.scan != nil && radar.had.isEmpty ? [] : out.add.filter { w in !radar.stood.contains { $0.id == w.fromRadar?.id } }
            guard tracker?.adopt(add: out.add + planes.add, drop: out.drop.union(planes.drop), tell: tell, change: planes.change) == true else { return }
            tracker?.tellAdded(news, on: world.radarName(unit))
            radar.at = shown.at
            radar.scan = nil
            radar.had = out.had
            radar.gone = out.gone
            radar.stood = out.stood
            if !tell.isEmpty, needsList() { owe() }
        }
        change { $0.radar = radar }
    }

    /// That radar's pairing code was read: it is told so with the next list,
    /// which goes now, and until it answers that one nothing more is asked:
    /// what it said, or has yet to say, of an earlier list is out of date.
    func codeRead(_ unit: String) {
        guard ready, saved.running, saved.unit == unit else { return }
        change {
            var radar = $0.radar.flatMap { $0.unit == unit ? $0 : nil } ?? .init(unit: unit)
            // a clock that was far ahead is not followed by the next list either
            let now = world.now()
            radar.read = $0.lastAt > now + 600 ? now - 1 : $0.lastAt
            $0.radar = radar
        }
        owe()
        kick()
    }

    /// The person takes one of them off: here now, and by the next list from
    /// the radar and every phone paired with it. False when it is still here.
    func takeOff(_ w: Watch, from list: WatchList) -> Bool {
        guard let from = w.fromRadar else {
            list.remove(w.id)
            return !list.watches.contains { $0.id == w.id }
        }
        // noted first, or it would come back by itself
        let told = from.unit == saved.unit
        if told {
            guard ready, change({
                var radar = $0.radar ?? .init(unit: from.unit)
                if !radar.allGone.contains(from.id) {
                    if w.target.kind == .flight {
                        radar.gone.append(from.id)
                    } else {
                        var planes = radar.planes ?? .init()
                        planes.gone.append(from.id)
                        radar.planes = planes
                    }
                }
                $0.radar = radar
            }) else { return false }
        }
        list.remove(w.id)
        guard list.watches.contains(where: { $0.id == w.id }) else { return true }
        if told { change { $0.radar?.gone.removeAll { $0 == from.id }; $0.radar?.planes?.gone.removeAll { $0 == from.id } } }
        return false
    }

    /// Settings: whether this phone may use it, and whether the radar has
    /// collected the list. The one thing asked while it is off.
    func look(unit: String?) async {
        guard load() else { return }
        if saved.running {
            await catchUp()
            kick()
            return
        }
        guard let unit = saved.unit ?? unit else { return }
        let held = await world.held(unit, [], nil)
        guard held.status == 200 || held.status == 404 else { return }
        if saved.allowed != held.allowed { change { $0.allowed = held.allowed } }
        settle()
        kick()
    }

    /// Once a minute while the app is open, on any screen: what was added at
    /// the radar is told then, not only when the list is opened.
    func lookWhileOpen() async {
        // not beside the list's own, nor before a wait the relay's trouble asks for is over
        guard ready, saved.running, saved.allowed, abs(world.now() - askedAt) >= Int(Self.lookEveryS) * 3 / 4 else { return }
        // only for what that answer itself made owed: a list the relay won't
        // take until its person does something is not sent again each minute
        let before = changes
        await catchUp()
        if retry == nil, changes != before { kick() }
    }

    private func holdTracker() {
        guard let tracker else { return }
        tracker.held = true
        holds += 1
        let mine = holds
        Task { [weak self] in
            await self?.world.sleep(Self.holdTrackerS)
            if self?.holds == mine { self?.tracker?.held = false }
        }
    }

    private func release() {
        holds += 1
        tracker?.held = false
    }

    // ---- a push while the app is open, and a tap ---------------------------------------------

    /// True when the notification is to be shown as it is. An alert that
    /// opened is told by the app's own banner instead, unless the app told
    /// of that moment itself.
    func arrived(_ info: [String: Any]) -> Bool {
        guard load(), let key = info["key"] as? String, let r = inbox.record(key) else { return true }
        noteTest(r)
        guard let tracker, r.alert.moment != .test else { return true }
        pass([(r, .banner)], to: tracker)
        return false
    }

    // ---- what the screens say ------------------------------------------------------------------

    /// Nothing of this is on any screen unless the relay offers it.
    var offered: Bool { saved.allowed }
    var covering: Bool { offered && alerting }
    /// The main radar was unpaired, and the person hasn't picked another.
    var picking: Bool { offered && saved.pick == true }
    /// And one of these flights waits for that.
    func picking(for watches: [Watch]) -> Bool {
        picking && watches.contains { WatchAlertList.shown($0, now: world.now()) }
    }
    /// The radar a flight is, or would be, shown on, as this phone calls it:
    /// neither while the person is to pick one. Nothing when none may be, and
    /// none may still have a list: until then anything can be made private.
    var showsOn: (unit: String?, name: String?)? {
        if picking { return (nil, nil) }
        guard let unit = saved.unit, offered || saved.running || saved.withdrawal?.unit == unit else { return nil }
        return (unit, world.radarName(unit))
    }
    /// What the person saved shows there, but for what they made private.
    var showsSaved: Bool {
        guard offered, saved.running, let unit = saved.unit, !notVetted, !mustScan(unit), let watches = watches() else { return false }
        return !waits(watches, for: unit) && watches.contains { WatchAlertList.shown($0, now: world.now()) }
    }
    /// Something was removed or made private, and the relay still has the list
    /// from before that.
    var changeNotSent: Bool {
        guard saved.running, saved.listOwed, let sent = saved.sent, let watches = watches() else { return false }
        let here = Set(watches.map(\.id.uuidString)), shown = Set(watches.filter(\.showOnRadar).map(\.id.uuidString))
        return !here.isSuperset(of: sent.marks.keys) || !shown.isSuperset(of: (sent.found ?? [:]).keys) || !Set(gone).isSubset(of: sent.gone ?? [])
    }

    /// That radar gets this phone's list and, by its own sealed word, will
    /// not take it until its pairing code has been scanned.
    func mustScan(_ unit: String) -> Bool {
        guard offered, saved.running, saved.unit == unit, let radar = saved.radar, radar.unit == unit, let refused = radar.scan else { return false }
        return refused > radar.read ?? 0
    }

    /// The main radar's last word, sealed, was not that it refuses this
    /// phone. The relay's, that it collected a list, doesn't say it took it.
    private var accepted: Bool {
        guard let radar = saved.radar, radar.unit == saved.unit else { return false }
        return radar.at > 0 && radar.scan == nil
    }

    /// The radar a flight was added at, as this phone calls it.
    func radarName(of w: Watch) -> String? { w.fromRadar.flatMap { world.radarName($0.unit) } }
    /// Said of a flight added at the radar; nothing for the person's own.
    func addedOn(_ w: Watch) -> String? { w.fromRadar == nil ? nil : WatchAlertWords.addedOn(radarName(of: w)) }

    /// Where one watch stands; nothing when there is nothing to say.
    func line(_ w: Watch) -> String? {
        guard covering, let unit = saved.unit else { return nil }
        if let why = WatchAlertList.why(w, sharesLocation: world.sharesLocation(unit), now: world.now()) { return WatchAlertWords.out(why) }
        let made = made()
        if leftOut.contains(w.id) || made?.out[w.id] == .tooMany { return WatchAlertWords.out(.tooMany) }
        guard went(w, made), let sent = saved.sent else { return WatchAlertWords.notSentYet }
        return sent.collected && saved.worked && !mustScan(unit) ? WatchAlertWords.sent : WatchAlertWords.waiting
    }

    /// What a flight added now would come to, true in every state: with alerts
    /// (and whether only while the app is open), and shown on the radar.
    /// `hasRoute`: it is known where it goes. The radar tells of no other
    /// (WatchAlertList.why).
    func trackLine(hasRoute: Bool) -> String {
        let shows = offered && saved.unit != nil && !notVetted && asking == nil && (made()?.entries.count ?? WatchAlertList.most) < WatchAlertList.most
        return WatchAlertWords.track(closed: covering && !notVetted && asking == nil && hasRoute, shows: shows)
    }

    /// Whether the radar is asked to tell of it with the app closed.
    func asks(_ w: Watch) -> Bool {
        guard covering, let unit = saved.unit, asking == nil || w.fromRadar != nil else { return false }
        return WatchAlertList.why(w, sharesLocation: world.sharesLocation(unit), now: world.now()) == nil
    }

    /// Where a flight or an aircraft stands with the radar's screen; nothing
    /// when there is nothing to say.
    func showLine(_ w: Watch) -> String? {
        guard showsOn != nil, w.target.kind == .flight || w.target.kind == .aircraft, w.fromRadar == nil else { return nil }
        // turned off, and the relay may still have the copy
        if !saved.running, saved.withdrawal != nil { return WatchAlertWords.ending }
        // just made private, and the list from before that is still out
        guard w.showOnRadar else { return saved.running && saved.sent?.found?[w.id.uuidString] != nil ? WatchAlertWords.notSentYet : nil }
        guard WatchAlertList.shown(w, now: world.now()) else {
            if w.target.kind == .aircraft { return WatchAlertWords.showNeedsHex }
            return WatchAlertList.isOverOnScreen(w, now: world.now()) ? nil : WatchAlertWords.showNeeds
        }
        if picking { return WatchAlertWords.pick }
        if notVetted { return WatchAlertWords.stranger }
        guard saved.running else { return WatchAlertWords.notSentYet }
        let made = made()
        if leftOut.contains(w.id) || made?.out[w.id] == .tooMany { return WatchAlertWords.showTooMany }
        guard went(w, made), let sent = saved.sent else { return WatchAlertWords.notSentYet }
        return sent.collected && accepted ? WatchAlertWords.sent : WatchAlertWords.waiting
    }

    /// The relay has this watch as it is, or nothing newer of it is owed.
    private func went(_ w: Watch, _ made: WatchAlertList.Made?) -> Bool {
        guard let mark = saved.sent?.marks[w.id.uuidString] else { return false }
        return !saved.listOwed || mark == made?.marks[w.id.uuidString]
    }

    var lasts: String? {
        guard offered, saved.running, let sent = saved.sent else { return nil }
        return WatchAlertWords.lasts(until: sent.at + WatchAlertBox.listLifeS)
    }
}
