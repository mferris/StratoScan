import Foundation
import Combine

/// The owner's watches, loaded from the phone and saved back on every
/// change (#153). Nothing is sent from here: it only says that the list
/// changed (`changed`). Flights that are over are dropped when the list is loaded and each
/// time the app comes to the front.
@MainActor
final class WatchList: ObservableObject {
    @Published private(set) var watches: [Watch] = []
    /// The file is a newer build's, or could not be read: nothing is saved.
    @Published private(set) var readOnly = false

    /// Who made a change: the person, or the app by itself (a match, a
    /// moment, a flight that is over).
    enum By { case person, itself }
    /// Each change, once it is saved.
    let changed = PassthroughSubject<By, Never>()

    private let file: WatchFile
    private var retry = false
    /// Where "done" is noted once flights from before are shown, while that
    /// couldn't be saved yet.
    private var showing: UserDefaults?

    init(file: WatchFile = WatchFile(directory: WatchFile.defaultDirectory()), now: Int = WatchList.now()) {
        self.file = file
        load(now: now)
    }

    enum AddResult: Equatable {
        case added(Watch)
        case refused(WatchRules.Refusal)
        /// Read-only, no secret could be made, or the save failed.
        case failed
    }

    /// Read the file again, then drop what is over.
    func load(now: Int = WatchList.now()) {
        let loaded = file.load()
        watches = loaded.watches
        readOnly = loaded.readOnly
        retry = loaded.retry
        prune(now: now)
    }

    /// The app came to the front: a file that could not be opened earlier
    /// (the phone had not been unlocked yet) is read now, and flights that
    /// are over are dropped.
    func becameActive(now: Int = WatchList.now()) {
        if retry { load(now: now) } else { prune(now: now) }
    }

    /// Add a watch. `aircraft` is the aircraft it is about, when one is
    /// known: a hidden aircraft or one in a private category is refused.
    @discardableResult
    func add(target: Watch.Target, role: Watch.Role? = nil, place: Watch.Place, moments: [Watch.Moment],
             note: String? = nil, aircraft: RawAircraft? = nil, groups: NotableGroups,
             now: Int = WatchList.now()) -> AddResult {
        if let no = WatchRules.refusal(target: target, aircraft: aircraft, groups: groups) { return .refused(no) }
        guard !readOnly,
              let watch = WatchRules.make(target: target, role: role, place: place, moments: moments,
                                          note: note, now: now, secret: Self.randomBytes) else { return .failed }
        guard save(watches + [watch]) else { return .failed }
        return .added(watch)
    }

    /// Add a watch by what is known of its aircraft, for one picked on
    /// screen (the app keeps no raw record of it): its database flags, the
    /// radar's private mark and its listing's category, any of them nothing
    /// when unknown. `matched` is what is known already: the route, and the
    /// aircraft when the person chose it.
    @discardableResult
    func add(target: Watch.Target, role: Watch.Role? = nil, place: Watch.Place, moments: [Watch.Moment],
             note: String? = nil, dbFlags: Int?, rarePrivate: Bool?, category: String?,
             matched: Watch.Matched? = nil, fromSearch: Bool = false, showOnRadar: Bool? = nil,
             groups: NotableGroups, now: Int = WatchList.now()) -> AddResult {
        if let no = WatchRules.refusal(target: target, dbFlags: dbFlags, rarePrivate: rarePrivate,
                                       category: category, groups: groups) { return .refused(no) }
        guard !readOnly,
              var watch = WatchRules.make(target: target, role: role, place: place, moments: moments,
                                          showOnRadar: showOnRadar, note: note, now: now, secret: Self.randomBytes) else { return .failed }
        watch.matched = matched
        if fromSearch { watch.fromSearch = true }
        guard save(watches + [watch]) else { return .failed }
        return .added(watch)
    }

    /// Put a changed watch in place of the one with its id, and save. False
    /// when there is no such watch, the list is read-only or the save
    /// failed: the list shown is then as it was.
    ///
    /// When the change gives the watch another aircraft (`matched.hex`) and
    /// `groups` is passed, that aircraft is put to the rules first, with
    /// what the caller knows of it: a hidden or private one is not saved.
    @discardableResult
    func update(_ watch: Watch, dbFlags: Int? = nil, rarePrivate: Bool? = nil, category: String? = nil,
                groups: NotableGroups? = nil) -> Bool {
        guard let i = watches.firstIndex(where: { $0.id == watch.id }) else { return false }
        if let groups, let hex = watch.matched?.hex, hex != watches[i].matched?.hex,
           WatchRules.refusal(target: watch.target, dbFlags: dbFlags, rarePrivate: rarePrivate,
                              category: category, groups: groups) != nil { return false }
        var next = watches
        next[i] = WatchRules.normalized(watch)
        guard next[i] != watches[i] else { return !readOnly }
        return save(next)
    }

    /// Several changed watches in one write: what the rules worked out in
    /// one pass, already put to the rules there. One whose id is not in the
    /// list (it was removed meanwhile) is left out. Whether a flight is
    /// private is the person's alone: never taken from an older copy here.
    @discardableResult
    func update(all changed: [Watch]) -> Bool {
        var next = watches
        for watch in changed {
            guard let i = next.firstIndex(where: { $0.id == watch.id }) else { continue }
            var watch = watch
            watch.showOnRadar = next[i].showOnRadar
            next[i] = WatchRules.normalized(watch)
        }
        guard next != watches else { return !readOnly }
        return save(next, by: .itself)
    }

    /// The flights and aircraft added at the radar's screen, as it now has
    /// them (#212): new ones in and ended ones out, in one write, and what was
    /// asked of one asked of the person's own in its place (`tell`). `change`:
    /// what the radar says anew of one, its aircraft and distance alone. False
    /// when it was not saved: the list is then as it was.
    func adopt(add: [Watch], drop: Set<UUID>, tell: [UUID: [Watch.Moment]] = [:], change: [Watch] = []) -> Bool {
        let next = watches.filter { !drop.contains($0.id) }.map { watch -> Watch in
            var w = watch
            if let new = change.first(where: { $0.id == w.id }) { w.target = new.target; w.place = new.place; w.fromSearch = new.fromSearch }
            w.moments += (tell[w.id] ?? []).filter { !w.moments.contains($0) }
            return w
        } + add
        guard next != watches else { return !readOnly }
        return save(next, by: .itself)
    }

    /// Every flight and aircraft in the list made private, in one write. False
    /// when it was not saved.
    func keepPrivate() -> Bool {
        let next = watches.map { watch -> Watch in
            var w = watch
            w.showOnRadar = false
            return w
        }
        guard next != watches else { return !readOnly }
        return save(next)
    }

    /// Remove a watch, and its secret with it.
    func remove(_ id: UUID, by: By = .person) {
        guard watches.contains(where: { $0.id == id }) else { return }
        save(watches.filter { $0.id != id }, by: by)
    }

    /// Drop the flights that are over, and what came from AeroDataBox six
    /// days after the relay's fetch (docs/flight-lookups.md): run when the
    /// list is loaded and each time the app comes to the front, before
    /// anything is shown, so the six days hold however long the app was
    /// closed.
    func prune(now: Int = WatchList.now()) {
        let kept = watches.filter { !WatchRules.isExpired($0, now: now) }.map { watch -> Watch in
            var w = watch
            if !FlightSearch.keepSchedule(w, now: now) { w.schedule = nil }
            if !FlightSearch.keepLookup(w, now: now) { w.lookup = nil }
            return w
        }
        guard kept != watches else { return }
        #if DEBUG
        let over = watches.filter { WatchRules.isExpired($0, now: now) }
        print("watches: \(over.count) over and dropped [\(Self.kinds(over))], \(kept.count) kept")
        #endif
        // Dropped from the list shown even where the file cannot be written.
        if !save(kept, by: .itself) { watches = kept }
    }

    static let shownOnceKey = "stratoscan.flights.showOnRadar"
    /// The same for the aircraft, which came to the radar's screen later.
    static let aircraftOnceKey = "stratoscan.aircraft.showOnRadar"

    /// Once on each phone: the flights already in the list are shown on the
    /// radar, as a new one is (#168), and once the aircraft. Until then
    /// `showOnRadar` was kept but no screen offered it, so none of them was
    /// ever made private.
    ///
    /// When it can't be saved the screens still say what will be so, and the
    /// next save of anything finishes it, with a flight made private
    /// meanwhile left private; else this is tried again. Nothing is shown on
    /// a radar before it is saved: what goes there is read from the file.
    func showFlightsOnce(in defaults: UserDefaults) {
        let flights = !defaults.bool(forKey: Self.shownOnceKey), aircraft = !defaults.bool(forKey: Self.aircraftOnceKey)
        guard !readOnly, flights || aircraft else { return }
        let next = watches.map { watch -> Watch in
            var w = watch
            if w.fromRadar == nil, (flights && w.target.kind == .flight) || (aircraft && w.target.kind == .aircraft) { w.showOnRadar = true }
            return w
        }
        if next == watches, showing == nil { return Self.shownOnce(defaults) }
        showing = defaults
        if !save(next, by: .itself), !readOnly { watches = next }
    }

    private static func shownOnce(_ defaults: UserDefaults) {
        defaults.set(true, forKey: shownOnceKey)
        defaults.set(true, forKey: aircraftOnceKey)
    }

    /// The list as it is shown is only ever what was saved, but for `prune`
    /// and `showFlightsOnce`.
    @discardableResult
    private func save(_ next: [Watch], by: By = .person) -> Bool {
        guard !readOnly else { return false }
        do {
            try file.save(next)
            watches = next
            showing.map(Self.shownOnce)
            showing = nil
            changed.send(by)
            return true
        } catch {
            if (error as? WatchFile.SaveError) == .newerFile { readOnly = true }
            return false
        }
    }

    nonisolated static func now() -> Int { Int(Date().timeIntervalSince1970) }

    /// The system's random bytes, for a watch's secret.
    nonisolated static func randomBytes(_ count: Int) -> Data? {
        var bytes = [UInt8](repeating: 0, count: count)
        guard SecRandomCopyBytes(kSecRandomDefault, count, &bytes) == errSecSuccess else { return nil }
        return Data(bytes)
    }

    private nonisolated static func kinds(_ list: [Watch]) -> String {
        list.map { $0.target.kind.rawValue }.joined(separator: ", ")
    }

    #if DEBUG
    /// For checking by hand that the list survives a restart and that a
    /// flight that is over is dropped: launch with -seedWatches. Adds four
    /// placeholder watches and one flight dated five days back, once (not
    /// while the list holds anything). Says only how many, and of which
    /// kinds.
    func seedIfAsked(arguments: [String] = ProcessInfo.processInfo.arguments, now: Int = WatchList.now()) {
        guard arguments.contains("-seedWatches"), watches.isEmpty, !readOnly else { return }
        func day(_ t: Int) -> String {
            let f = DateFormatter()
            f.locale = Locale(identifier: "en_US_POSIX")
            f.timeZone = TimeZone(identifier: "UTC")
            f.dateFormat = "yyyy-MM-dd"
            return f.string(from: Date(timeIntervalSince1970: TimeInterval(t)))
        }
        let here = Watch.Place(kind: .me)
        let seeds: [(Watch.Target, Watch.Role?, [Watch.Moment])] = [
            (.init(kind: .flight, number: "DAL123", date: day(now), callsign: "DAL123"), .meeting, [.approach, .landed]),
            (.init(kind: .aircraft, hex: "a00001", reg: "N12345"), nil, [.heard, .near]),
            (.init(kind: .type, typeCode: "A388"), nil, [.near]),
            (.init(kind: .group, group: "display_teams"), nil, [.near]),
            (.init(kind: .flight, number: "DAL123", date: day(now - 5 * 86_400), callsign: "DAL123"), .following, [.landed]),
        ]
        let made = seeds.compactMap { target, role, moments in
            WatchRules.make(target: target, role: role, place: here, moments: moments,
                            now: now, secret: Self.randomBytes)
        }
        guard save(watches + made) else { print("watches: seed not saved"); return }
        print("watches: seeded \(made.count) [\(Self.kinds(made))]")
    }
    #endif
}
