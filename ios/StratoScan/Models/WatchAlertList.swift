import CryptoKit
import Foundation

/// What of the person's list goes to their radar, for its screen (#168) and
/// for alerts with the app closed (#159): which watches, and which of their
/// fields. A flight goes when either wants it, and says which. Each field is
/// copied by name into the sealed list's own types, so the note, a saved
/// place, who the list is shared with, and all of the airline's schedule but
/// its two times can't go by mistake. The time is passed in; nothing here is kept, sent or
/// logged.
enum WatchAlertList {
    /// Why a watch is not told about.
    enum Out: Equatable {
        /// Switched off for this one.
        case off
        /// Over, or everything it asked for has been told: nothing more
        /// could come, so where it was last is no longer sent either.
        case over
        /// Nothing is asked for that a radar could tell.
        case noMoments
        /// A flight with no callsign or no destination.
        case noRoute
        /// An aircraft with no address yet.
        case notIdentified
        /// "Near me", and that radar isn't told where the phone is.
        case noLocation
        /// More than a list holds.
        case tooMany
        /// Types, groups and other places: not in this version.
        case notOffered
    }

    static let most = WatchAlertBox.listMostWatches
    /// The radar measures no farther than this.
    static let nearMostNm = 50.0
    private static let rejectedMost = 20
    private static let firedMost = 20

    /// Nothing when the radar is to tell of it. `sharesLocation`: the chosen
    /// radar is told where the phone is.
    static func why(_ w: Watch, sharesLocation: Bool, now: Int) -> Out? {
        // the radar's own, which it knows: only whether to tell this phone
        if w.fromRadar != nil, w.target.kind != .flight {
            return w.alertsClosed == false ? .off : w.moments.contains(.near) ? nil : .noMoments
        }
        switch w.target.kind {
        case .type, .group: return .notOffered
        case .flight:
            if w.alertsClosed == false { return .off }
            if isOver(w, now: now) { return .over }
            let told = Set((w.matched?.fired ?? []).map(\.moment))
            let wanted = Set(w.moments).subtracting([.near])
            if wanted.isEmpty { return .noMoments }
            if wanted.isSubset(of: told) { return .over }
            if short(w.target.callsign) == nil || position(w.matched?.destinationPos) == nil { return .noRoute }
            return nil
        case .aircraft:
            if w.alertsClosed == false { return .off }
            if !w.moments.contains(.near) { return .noMoments }
            if address(w.target.hex) == nil { return .notIdentified }
            switch w.place.kind {
            case .radar: return nil
            case .me: return sharesLocation ? nil : .noLocation
            case .saved, .open: return .notOffered
            }
        }
    }

    static func isOver(_ w: Watch, now: Int) -> Bool {
        let status = w.schedule?.status
        return WatchRules.isExpired(w, now: now) || w.matched?.over == true || status == "cancelled" || status == "arrived"
            || w.matched?.state == .landed || (w.matched?.fired ?? []).contains { $0.moment == .landed }
    }

    /// Whether the radar's screen is to show it (#168): a flight not made
    /// private and not over, that the radar can find. With its aircraft known
    /// it needs no route: it then has no path and no landing time there. Or
    /// an aircraft of the person's own, not made private, by its address.
    static func shown(_ w: Watch, now: Int) -> Bool {
        if w.target.kind == .aircraft { return w.showOnRadar && w.fromRadar == nil && address(w.target.hex) != nil }
        guard w.target.kind == .flight, w.showOnRadar, !isOverOnScreen(w, now: now) else { return false }
        return findable(w)
    }

    /// Over, as the app's own list has it: the airline's word alone doesn't
    /// end a flight whose aircraft is still in the air.
    static func isOverOnScreen(_ w: Watch, now: Int) -> Bool {
        guard w.matched?.state != .probablyLanded else { return true }
        var w = w
        if w.matched?.hex != nil, (w.matched?.state ?? .waiting) != .waiting { w.schedule?.status = "unknown" }
        return isOver(w, now: now)
    }

    /// The radar has something to know the flight by.
    static func findable(_ w: Watch) -> Bool {
        address(w.matched?.hex) != nil || (short(w.target.callsign) != nil && position(w.matched?.destinationPos) != nil)
    }

    struct Made: Equatable {
        var entries: [WatchAlertBox.List.Entry] = []
        /// Those saved at the radar's screen that the person wants to be told of.
        var nears: [WatchAlertBox.List.Near] = []
        /// Why each watch that is not in the list isn't.
        var out: [UUID: Out] = [:]

        /// Each one's version (WatchAlertList.mark), by the watch's id.
        var marks: [String: String] {
            Dictionary(entries.map { ($0.id.uuidString, mark($0)) } + nears.map { ($0.id.uuidString, "near " + $0.own.uuidString) },
                       uniquingKeysWith: { a, _ in a })
        }
        mutating func leave(_ ids: Set<UUID>) {
            entries.removeAll { ids.contains($0.id) }
            nears.removeAll { ids.contains($0.id) }
        }
        /// Too long to send: the least of it goes, first what is only shown,
        /// then those the radar's own screen tells of. False when nothing is left.
        mutating func shorten() -> Bool {
            if entries.last?.moments.isEmpty == false || entries.isEmpty, !nears.isEmpty { nears.removeLast(); return true }
            return entries.popLast() != nil
        }
    }

    /// The list, at most twenty. What the radar is to tell of comes first,
    /// flights by their day and then aircraft; what is only shown comes last,
    /// so that none of them costs an alert its place. `alerting`: alerts with
    /// the app closed are on.
    static func make(_ watches: [Watch], sharesLocation: Bool, now: Int, alerting: Bool = true) -> Made {
        var made = Made()
        var going: [(watch: Watch, alerts: Bool)] = []
        for w in watches {
            let why = alerting ? Self.why(w, sharesLocation: sharesLocation, now: now) : .off
            if let from = w.fromRadar, w.target.kind != .flight {
                if let why { made.out[w.id] = why } else if made.nears.count == most { made.out[w.id] = .tooMany } else {
                    made.nears.append(.init(id: w.id, own: from.id, secret: w.secret))
                }
                continue
            }
            if let why, !shown(w, now: now) { made.out[w.id] = why } else { going.append((w, why == nil)) }
        }
        func rank(_ x: (watch: Watch, alerts: Bool)) -> Int { (x.alerts ? 0 : 2) + (x.watch.target.kind == .flight ? 0 : 1) }
        going.sort { a, b in rank(a) == rank(b) ? Watch.chronological(a.watch, b.watch) : rank(a) < rank(b) }
        for x in going.dropFirst(most) { made.out[x.watch.id] = .tooMany }
        made.entries = going.prefix(most).map { entry($0.watch, alerts: $0.alerts, shows: shown($0.watch, now: now)) }
        return made
    }

    /// One watch as the radar gets it. With no alerts wanted it asks for no
    /// moment, and the radar tells of none.
    static func entry(_ w: Watch, alerts: Bool = true, shows: Bool = false) -> WatchAlertBox.List.Entry {
        let flight = w.target.kind == .flight
        let t = w.target
        let target = flight
            ? WatchAlertBox.List.Target(kind: "flight", number: short(t.number), date: t.date.flatMap { WatchRules.dayStart($0) == nil ? nil : $0 },
                                        dateIs: t.dateIs?.rawValue, callsign: short(t.callsign))
            : WatchAlertBox.List.Target(kind: "aircraft", hex: address(t.hex), reg: short(t.reg))
        let place = flight ? nil : WatchAlertBox.List.Place(kind: w.place.kind == .me ? "me" : "radar",
                                                            nm: w.place.nm.flatMap { $0.isFinite ? min(max($0, 1), nearMostNm) : nil })
        return .init(id: w.id, created: w.created, expires: flight ? WatchRules.expiresAt(w) : nil, target: target, place: place,
                     moments: alerts ? w.moments.filter { ($0 == .near) != flight }.map(\.rawValue) : [], secret: w.secret,
                     matched: w.matched.map(matched), schedule: flight ? schedule(w) : nil, show: shows ? true : nil, own: flight ? w.fromRadar?.id : nil)
    }

    /// What is known of a shown flight's aircraft: nothing, which it is, or
    /// that it has flown too. Each change is worth a new list
    /// (WatchListReporter). A digest: no aircraft is named beside the list.
    static func found(_ e: WatchAlertBox.List.Entry) -> String {
        guard let m = e.matched, let hex = m.hex else { return "" }
        let flown = m.airborneAt != nil || !["waiting", nil].contains(m.state)
        return Data(SHA256.hash(data: e.secret + Data("\(hex) \(flown)".utf8)).prefix(12)).base64EncodedString()
    }

    /// The airline's two times, by the rules' own reading of them, and until
    /// when they may be kept anywhere. Both or nothing.
    private static func schedule(_ w: Watch) -> WatchAlertBox.List.Schedule? {
        guard let s = w.schedule, let times = WatchMatch.scheduleTimes(w) else { return nil }
        let until = s.fetchedAt + FlightSearch.keepS
        guard [times.dep, times.arr, until].allSatisfy({ (1...99_999_999_999).contains($0) }) else { return nil }
        return .init(from: .init(sched: times.dep), to: .init(sched: times.arr), until: until)
    }

    private static func matched(_ m: Watch.Matched) -> WatchAlertBox.List.Matched {
        let last = m.last.flatMap { h -> WatchAlertBox.List.Heard? in
            guard position([h.lat, h.lon]) != nil else { return nil }
            return .init(lat: h.lat, lon: h.lon, altFt: within(h.altFt, -100_000...1_000_000), ground: h.ground,
                         gs: within(h.gs, 0...100_000), track: within(h.track, -360...360),
                         vrate: within(h.vrate, -1_000_000...1_000_000), callsign: short(h.callsign), at: h.at, antenna: h.antenna)
        }
        let fired = m.fired.map { $0.suffix(firedMost).map { f in
            WatchAlertBox.List.Fired(moment: f.moment.rawValue, at: f.at, certain: f.certain, timeEstimated: f.timeEstimated,
                                     etaS: f.etaS.flatMap { (0...10_000_000).contains($0) ? $0 : nil }, visit: f.visit)
        } }
        return .init(hex: address(m.hex), reg: short(m.reg), callsign: short(m.callsign), origin: short(m.origin),
                     destination: short(m.destination), originPos: position(m.originPos), destinationPos: position(m.destinationPos),
                     routeUnconfirmed: m.routeUnconfirmed, confirmed: m.confirmed,
                     rejected: m.rejected.map { Array($0.compactMap(address).suffix(rejectedMost)) }, state: m.state?.rawValue,
                     firstMatchedAt: m.firstMatchedAt, lastSeenAt: m.lastSeenAt, landedAt: m.landedAt, last: last,
                     airborneAt: m.airborneAt, awaySince: m.awaySince, elsewhere: m.elsewhere, over: m.over,
                     nearAt: m.nearAt, visit: m.visit, fired: fired)
    }

    /// What tells one version of a watch from the next, where it is and when
    /// it was heard left out: a position alone never causes a new list.
    static func mark(_ entry: WatchAlertBox.List.Entry) -> String {
        var e = entry
        e.expires = nil          // counted from when it was last heard
        e.matched?.last = nil
        e.matched?.lastSeenAt = nil
        e.matched?.nearAt = nil
        if let s = e.schedule {
            // It moves with every look at the same times: only whether the
            // radar may keep them for the whole flight counts.
            e.schedule?.until = s.until >= s.to.sched + WatchMatch.departLateS ? 1 : 0
        }
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.sortedKeys]
        let data = (try? encoder.encode(e)) ?? Data()
        return Data(SHA256.hash(data: data).prefix(12)).base64EncodedString()
    }

    // The radar refuses a whole list for one field it can't read, so a field
    // that is not what it should be is left out here.

    /// 1 to 12 plain printed characters.
    private static func short(_ s: String?) -> String? {
        guard let s, (1...12).contains(s.utf8.count), s.utf8.allSatisfy({ (32...126).contains($0) }) else { return nil }
        return s
    }
    private static func address(_ s: String?) -> String? {
        guard let h = s?.lowercased(), h.utf8.count == 6,
              h.utf8.allSatisfy({ (48...57).contains($0) || (97...102).contains($0) }) else { return nil }
        return h
    }
    private static func within(_ x: Double?, _ range: ClosedRange<Double>) -> Double? { x.flatMap { range.contains($0) ? $0 : nil } }
    private static func position(_ p: [Double]?) -> [Double]? {
        guard let p, p.count == 2, (-90...90).contains(p[0]), (-180...180).contains(p[1]) else { return nil }
        return p
    }
}

/// The flights, aircraft and types added at the radar's own screen, brought
/// into this phone's list (#212).
enum RadarFlights {
    struct Outcome: Equatable {
        var add: [Watch] = []
        var drop: Set<UUID> = []
        /// The radar's ids: those this phone has taken in, now or before, and
        /// those the person took off here. Only of flights the radar still has.
        var had: [UUID] = []
        var gone: [UUID] = []
        var stood: [Stood] = []
        /// What the person had asked of the radar's flight, for their own that
        /// now stands for it.
        var tell: [UUID: [Watch.Moment]] = [:]
        /// Aircraft here already of which the radar now says something else:
        /// its address, once heard, or another distance.
        var change: [Watch] = []
    }

    /// The person's own flight stands for the radar's. When the app itself
    /// lets it go, it was over, and the radar's is not news; when the person
    /// does (`own` is nil then), the radar's comes in, asked what it was.
    struct Stood: Codable, Equatable {
        var id: UUID
        var own: UUID?
        var moments: [Watch.Moment] = []
    }

    /// `shown` is all the radar has now. One this phone had and dropped by
    /// itself doesn't come back. The person's own flight of the same callsign
    /// and day stands for the radar's. Nothing when no secret could be made.
    static func reconcile(_ shown: [WatchAlertBox.Shown.Flight], watches: [Watch], had: [UUID], gone: [UUID], stood: [Stood] = [], unit: String, now: Int,
                          secret: (Int) -> Data?) -> Outcome? {
        var out = Outcome()
        let here = watches.filter { $0.fromRadar?.unit == unit && $0.target.kind == .flight }
        var keep: Set<UUID> = []
        for f in shown {
            if gone.contains(f.id) { out.gone.append(f.id); continue }
            let mine = here.first { $0.fromRadar?.id == f.id }, was = stood.first { $0.id == f.id }
            if let own = watches.first(where: { isSame($0, f) }) {
                out.stood.append(.init(id: f.id, own: own.id, moments: mine?.moments ?? was?.moments ?? []))
                if let asked = mine?.moments, !asked.isEmpty { out.tell[own.id] = asked }
                continue
            }
            out.had.append(f.id)
            if let mine {
                keep.insert(mine.id)
            } else if let own = was?.own, !watches.contains(where: { $0.id == own }) {
                continue        // it was over
            } else if was != nil || !had.contains(f.id) {
                guard var new = watch(f, unit: unit, now: now, secret: secret) else { return nil }
                new.moments = was?.moments ?? []
                if !WatchRules.isExpired(new, now: now) { out.add.append(new) }
            }
        }
        out.drop = Set(here.map(\.id)).subtracting(keep)
        return out
    }

    /// The same for the aircraft and types: the person's own watch of the
    /// same aircraft stands for the radar's. One the phone let go by itself
    /// (it may not be watched) doesn't come back either.
    static func reconcile(_ shown: [WatchAlertBox.Shown.Aircraft], watches: [Watch], had: [UUID], gone: [UUID], stood: [Stood] = [], unit: String, now: Int,
                          secret: (Int) -> Data?) -> Outcome? {
        var out = Outcome()
        let here = watches.filter { $0.fromRadar?.unit == unit && $0.target.kind != .flight }
        var keep: Set<UUID> = []
        for a in shown {
            if gone.contains(a.id) { out.gone.append(a.id); continue }
            let mine = here.first { $0.fromRadar?.id == a.id }, was = stood.first { $0.id == a.id }
            if let own = watches.first(where: { isSame($0, a) }) {
                out.stood.append(.init(id: a.id, own: own.id, moments: mine?.moments ?? was?.moments ?? []))
                if let asked = mine?.moments, !asked.isEmpty { out.tell[own.id] = asked }
                continue
            }
            out.had.append(a.id)
            if var mine {
                keep.insert(mine.id)
                let before = mine
                mine.target.hex = a.hex ?? mine.target.hex
                mine.target.reg = a.reg ?? mine.target.reg
                if a.hex != nil { mine.fromSearch = nil }       // the radar has said which one it is
                mine.place.nm = Double(a.nm)
                if mine != before { out.change.append(mine) }
            } else if let own = was?.own, !watches.contains(where: { $0.id == own }) {
                continue
            } else if was != nil || !had.contains(a.id) {
                let target = a.type.map { Watch.Target(kind: .type, typeCode: $0) } ?? .init(kind: .aircraft, hex: a.hex, reg: a.reg)
                guard var new = WatchRules.make(target: target, place: .init(kind: .radar, nm: Double(a.nm)), moments: was?.moments ?? [],
                                                showOnRadar: false, now: now, secret: secret) else { return nil }
                new.fromRadar = .init(unit: unit, id: a.id)
                // Only typed, and not known to the radar: as one made from a
                // search, so that a hidden one never goes, and nothing tells.
                if a.type == nil, a.hex == nil { new.fromSearch = true }
                out.add.append(new)
            }
        }
        out.drop = Set(here.map(\.id)).subtracting(keep)
        return out
    }

    private static func isSame(_ w: Watch, _ a: WatchAlertBox.Shown.Aircraft) -> Bool {
        guard w.fromRadar == nil else { return false }
        if let type = a.type { return w.target.kind == .type && w.target.typeCode == type }
        guard w.target.kind == .aircraft else { return false }
        if let hex = a.hex, let mine = w.target.hex, !mine.isEmpty { return mine.lowercased() == hex }
        func key(_ s: String?) -> String { WatchMatch.unspaced(s ?? "", also: "-").uppercased() }
        return !key(a.reg).isEmpty && key(w.target.reg) == key(a.reg)
    }

    /// The person's own flight, and the same one.
    private static func isSame(_ w: Watch, _ f: WatchAlertBox.Shown.Flight) -> Bool {
        w.fromRadar == nil && w.target.kind == .flight && w.target.dateIs != .arrival && w.target.date == f.date
            && w.target.callsign.map(WatchMatch.normalCallsign) == WatchMatch.normalCallsign(f.callsign)
    }

    /// It tells of nothing until the person turns that on, and isn't sent
    /// back to be shown on the screen it came from.
    private static func watch(_ f: WatchAlertBox.Shown.Flight, unit: String, now: Int, secret: (Int) -> Data?) -> Watch? {
        var w = WatchRules.make(target: .init(kind: .flight, number: f.number, date: f.date, callsign: WatchMatch.normalCallsign(f.callsign)),
                                place: .init(kind: .open), moments: [], showOnRadar: false, now: now, secret: secret)
        var m = Watch.Matched(origin: f.from.code, destination: f.to.code)
        m.originPos = f.from.pos
        m.destinationPos = f.to.pos
        w?.matched = m
        w?.fromRadar = .init(unit: unit, id: f.id)
        return w
    }
}

/// What the app says of all this: one short plain line each.
enum WatchAlertWords {
    static let title = "Flights and aircraft, app closed"
    static let offered = "Your radar can tell you about them while StratoScan is closed."
    static let who = "Your radar gets a locked copy of what you watch, and shows your flights and aircraft. Our server can't read it."
    static let ending = "Taking your list back. It keeps trying until that's done."
    static let lost = "This was turned off: its settings couldn't be read."
    static let phoneID = "This phone's id, for your radar"
    static let away = "While you were away"
    static let test = "Test it again"
    static let testWaiting = "Waiting for your radar. This can take 15 minutes."
    static let testWorked = "Working"
    static let testFailed = "Your radar didn't answer."
    static let testCauses = "It may be off, not accept this phone, or have the wrong time."
    static let notSentYet = "Not sent yet"
    static let waiting = "Waiting for your radar"
    static let stranger = "Not sent while an unknown radar is listed under Paired radars."
    static let scanAgain = "To share flights and aircraft with this radar, scan its pairing code again."
    static let watchSwitch = "Also while StratoScan is closed"
    static let heard = "With the app closed, your radar can only tell you what its antenna hears."
    /// True of a closed app only: on screen, the public network tells of a
    /// takeoff anywhere (2026-12-27).
    static let flightHeard = "With the app closed, takeoff and landing alerts are only available at radar locations."
    static let kept = "Your radar gets a locked copy. Not in backups."
    static let keptShown = "Your radar gets a locked copy and shows them on its screen, except private ones. Not in backups."
    /// Something was removed or made private, and hasn't gone yet.
    static let changeNotSent = "Your last changes aren't sent to your radar yet."

    /// In place of the lines that say "while it is open on screen".
    static let nearAdded = "StratoScan will alert you when it's near your radar."
    // on the radar's screen (#168)
    static func showSwitch(_ radar: String?) -> String { "Show on \(radar ?? "your radar")" }
    static func showQuestion(_ radar: String?) -> String { "Show your saved flights and aircraft on \(radar.map { $0 + "'s" } ?? "your radar's") screen?" }
    static let showYes = "Show them"
    static let showNo = "Keep them private"
    /// When pairing makes that radar the main one.
    static let canShow = "Your saved flights and aircraft can show on its screen."
    static let pick = "Your flights and aircraft aren't shown until you choose a radar."
    static let pickLabel = "Show them on"
    static let pickNone = "Choose"
    static let showNote = "Anyone near your radar can see it there."
    static let showNeeds = "Your radar needs its callsign and where it flies to, or its aircraft."
    static let showNeedsHex = "Your radar must hear it once first."
    static let showTooMany = "Not shown: your radar takes \(WatchAlertList.most) at most."

    // added at the radar's screen (#212)
    static func addedOn(_ radar: String?) -> String { "Added on \(radar ?? "the radar")" }
    static let addedNote = "Off until you turn them on. This phone only."
    static let typeNeeds = "Your radar tells of a type once alerts with the app closed are on, in Settings."
    static func removeTitle(_ flight: String) -> String { "Remove \(flight) everywhere?" }
    static func removeNote(_ radar: String?) -> String { "It goes from \(radar ?? "the radar") and every phone paired with it." }
    static let removeYes = "Remove everywhere"

    /// Under "Track this flight": what it comes to on this phone.
    static func track(closed: Bool, shows: Bool) -> String {
        switch (closed, shows) {
        case (true, true): return "Saved, with alerts, and shown on your radar"
        case (true, false): return "Saved, with alerts"
        case (false, true): return "Saved, shown on your radar, with alerts while StratoScan is open"
        case (false, false): return "Saved, with alerts while StratoScan is open"
        }
    }

    static let empty = "Nothing yet. Add a flight you are taking or meeting, to be told when it takes off, is on approach and lands."

    /// Only that it was sent. A radar quietly leaves out an aircraft that is
    /// hidden, and doesn't say so to the phone, so "your radar has it" could
    /// be untrue.
    static let sent = "Sent to your radar"

    /// Why a watch is not told about with the app closed; nothing when that
    /// is plain already.
    static func out(_ why: WatchAlertList.Out) -> String? {
        switch why {
        case .off, .over, .notOffered: return nil
        case .noMoments: return "Nothing is chosen for your radar to tell you."
        case .noRoute: return "Your radar needs its callsign and where it flies to."
        case .notIdentified: return "Your radar must hear it once first."
        case .noLocation: return "Your radar isn't told where this phone is."
        case .tooMany: return "Not covered: your radar takes \(WatchAlertList.most) at most."
        }
    }

    static func lasts(until: Int, locale: Locale = .current, timeZone: TimeZone = .current) -> String {
        let style = Date.FormatStyle(locale: locale, timeZone: timeZone).month(.abbreviated).day()
        return "Lasts until \(Date(timeIntervalSince1970: TimeInterval(until)).formatted(style)). Opening the app renews it."
    }
}
