import Foundation

// The rules that find a watched flight, say where it is and what it has
// reached (#154), and what goes with them: where to look for it (#164), how
// often, its trail (#171), reading a flight number (#163) and what the map
// draws (#161). Written down in docs/watch-rules.md and pinned by
// tests/fixtures/watch-rules.json, which the radar's own copy is held to as
// well.
//
// Everything here is pure: aircraft, places and `now` are passed in. No
// clock is read, nothing is asked of anyone and nothing is logged.

// ---- an aircraft, as the rules see it -------------------------------------------

/// One aircraft in one answer. Times are whole Unix seconds; distances nm.
struct WatchAircraft: Equatable {
    var hex: String
    var flight: String?
    var reg: String?
    var typeCode: String?
    var lat: Double?
    var lon: Double?
    /// Barometric feet; nothing on the ground or when unknown.
    var altFt: Double?
    var ground: Bool
    var gs: Double?
    var track: Double?
    var vrate: Double?
    /// When the position was heard: `now - round(seenPos)`.
    var at: Int
    /// Heard by the radar's own antenna.
    var antenna: Bool
    /// The record carries a radar's own labels (the core feed). The
    /// network's records carry none, so a private category cannot be told
    /// from them.
    var labelled: Bool
    var dbFlags: Int?
    var group: String?
    var isPrivate: Bool?
    var category: String?

    init(hex: String, flight: String? = nil, reg: String? = nil, typeCode: String? = nil,
         lat: Double? = nil, lon: Double? = nil, altFt: Double? = nil, ground: Bool = false,
         gs: Double? = nil, track: Double? = nil, vrate: Double? = nil, at: Int,
         antenna: Bool, labelled: Bool, dbFlags: Int? = nil, group: String? = nil,
         isPrivate: Bool? = nil, category: String? = nil) {
        self.hex = hex; self.flight = flight; self.reg = reg; self.typeCode = typeCode
        self.lat = lat; self.lon = lon; self.altFt = altFt; self.ground = ground
        self.gs = gs; self.track = track; self.vrate = vrate; self.at = at
        self.antenna = antenna; self.labelled = labelled; self.dbFlags = dbFlags; self.group = group
        self.isPrivate = isPrivate; self.category = category
    }

    /// From a record of the radar's core feed, or one of the network's
    /// (docs/watch-rules.md, section 1). `antenna`: its `source` is missing
    /// or "antenna". `labelled`: its `source` is not "network". A position
    /// with no age is taken as heard at `now`.
    init(record a: RawAircraft, now: Int) {
        let flight = a.flight?.trimmingCharacters(in: CharacterSet(charactersIn: " \t\n\r"))
        self.init(hex: a.hex, flight: flight?.isEmpty == false ? flight : nil, reg: a.reg,
                  typeCode: a.feedType?.code, lat: a.lat, lon: a.lon, altFt: a.altBaro?.feetValue,
                  ground: a.altBaro?.isGround == true, gs: a.gs, track: a.track, vrate: a.vrate,
                  at: now - Int(((a.seenPos ?? 0) + 0.5).rounded(.down)),
                  antenna: a.source == nil || a.source == "antenna", labelled: a.source != "network",
                  dbFlags: a.dbFlags, group: a.rare?.group, isPrivate: a.rare?.isPrivate,
                  category: a.notable?.category)
    }
}

/// Where the radar and the phone are, each [lat, lon], when known. A saved
/// place is in the watch itself.
struct WatchPlaces: Equatable {
    var radar: [Double]?
    var me: [Double]?

    init(radar: [Double]? = nil, me: [Double]? = nil) {
        self.radar = radar; self.me = me
    }
}

// ---- matching, states, estimates and moments (#154) -----------------------------

enum WatchMatch {
    // Every number has the name the spec gives it (MATCH_BEFORE_S is
    // matchBeforeS), and the test holds each to the fixture's.
    static let earthNm = 3440.065
    static let matchBeforeS = 43_200
    static let matchAfterS = 129_600
    static let matchOriginNm = 50.0
    static let matchRouteNm = 100.0
    static let matchHeadingDeg = 90.0
    static let matchStaleS = 180
    static let matchClimbFpm = 300.0
    static let departSlackS = 10_800
    static let departLateS = 21_600
    static let edgeInsideS = 3_600
    static let groundEarlyS = 7_200
    static let matchCruiseKt = 450.0
    static let estimateAfterS = 60
    static let estimateBendS = 120
    static let estimateMinGsKt = 40.0
    static let estimateNoDestMaxS = 7_200
    static let lostAfterS = 1_800
    static let turnedAwayDeg = 90.0
    static let turnedAwayS = 300
    static let turnedAwayOutsideNm = 30.0
    static let etaSlowNm = 40.0
    static let etaSlowKt = 210.0
    static let etaFinalNm = 10.0
    static let etaFinalKt = 150.0
    static let nearDefaultNm = 10.0
    static let nearRearmS = 3_600
    static let nearAlertKeepS = 86_400
    static let tookOffNm = 10.0
    static let tookOffLateS = 1_800
    static let approachNm = 50.0
    static let approachDescentFpm = -300.0
    static let landedNm = 5.0
    static let landedSeenS = 300
    static let probablyLandedNm = 10.0
    static let probablyLandedGsKt = 200.0
    static let probablyLandedAfterS = 300
    static let probablyLandedAltFt = 2_000.0
    static let probablyLandedHighAfterS = 900
    /// What every once-only key's message begins with.
    static let momentKeyPrefix = "stratoscan-watch-moment-v2:"

    /// Why the person is asked which aircraft is the flight.
    enum Doubt: String, Equatable { case several, edge, unclear, noOrigin = "no_origin" }

    /// What looking for a flight's aircraft found.
    enum Found: Equatable {
        case none
        case match(String)
        /// The addresses to choose from, in the order they were given.
        case doubtful([String], Doubt)
    }

    /// A callsign in the form it is compared in: upper case, spaces
    /// removed, and for three letters followed by a digit the leading zeros
    /// of the number dropped. Any other text is compared as it stands.
    static func normalCallsign(_ s: String) -> String {
        let text = unspaced(s).uppercased()
        guard let (letters, rest) = lettersAndNumber(text) else { return text }
        return letters + withoutLeadingZeros(rest)
    }

    /// A text without the spaces the rules know (space, tab, line feed,
    /// carriage return) and without any of `more`. Every other character is
    /// kept: the radar's copy of the rules reads text the same way.
    static func unspaced(_ s: String, also more: String = "") -> String {
        let out = (" \t\n\r" + more).unicodeScalars
        return String(String.UnicodeScalarView(s.unicodeScalars.filter { !out.contains($0) }))
    }

    /// A text one Unicode scalar at a time, so that a mark joined to a
    /// letter or a digit is never read as part of it.
    static func scalars(_ s: String) -> [Character] { s.unicodeScalars.map { Character($0) } }

    /// Whether two texts are the same, scalar for scalar.
    static func same(_ a: String, _ b: String) -> Bool { a.unicodeScalars.elementsEqual(b.unicodeScalars) }

    /// Three letters and what follows them, when that begins with a digit.
    static func lettersAndNumber(_ text: String) -> (String, String)? {
        let chars = scalars(text)
        guard chars.count > 3, chars.prefix(3).allSatisfy(isLetter), isDigit(chars[3]) else { return nil }
        return (String(chars.prefix(3)), String(chars.dropFirst(3)))
    }

    /// A number with its leading zeros dropped; all zeros is "0", and one
    /// that would then begin with a letter keeps a zero.
    static func withoutLeadingZeros(_ number: String) -> String {
        let cut = scalars(number).drop(while: isZero)
        return (cut.first.map(isDigit) == true ? "" : "0") + String(cut)
    }

    /// The shapes a callsign's number takes: one to four digits, one to
    /// three digits and a letter, or one or two digits and two letters.
    static func isNumberShape(_ number: String) -> Bool {
        let chars = scalars(number)
        let digits = chars.prefix(while: isDigit).count
        let letters = chars.count - digits
        guard chars.dropFirst(digits).allSatisfy(isLetter) else { return false }
        switch letters {
        case 0: return (1...4).contains(digits)
        case 1: return (1...3).contains(digits)
        case 2: return (1...2).contains(digits)
        default: return false
        }
    }

    // A to Z and 0 to 9, no others: not a digit of another script, and
    // not a sign that only compares equal to a letter.
    static func isLetter(_ c: Character) -> Bool { plain(c).map { (65...90).contains($0) } ?? false }
    static func isDigit(_ c: Character) -> Bool { plain(c).map { (48...57).contains($0) } ?? false }
    static func isZero(_ c: Character) -> Bool { plain(c) == 48 }
    private static func plain(_ c: Character) -> UInt32? {
        c.unicodeScalars.count == 1 ? c.unicodeScalars.first?.value : nil
    }

    // ---- geometry ----

    private static func rad(_ deg: Double) -> Double { deg * .pi / 180 }
    private static func deg(_ rad: Double) -> Double { rad * 180 / .pi }
    private static func clamp(_ x: Double) -> Double { max(-1, min(1, x)) }
    private static func mod(_ x: Double, _ m: Double) -> Double {
        let r = x.truncatingRemainder(dividingBy: m)
        return r < 0 ? r + m : r
    }
    static func round(_ x: Double) -> Int { Int((x + 0.5).rounded(.down)) }

    /// The angle between two points, in radians.
    private static func angle(_ a: [Double], _ b: [Double]) -> Double {
        let la1 = rad(a[0]), la2 = rad(b[0]), dLon = rad(b[1] - a[1])
        let h = pow(sin((la2 - la1) / 2), 2) + cos(la1) * cos(la2) * pow(sin(dLon / 2), 2)
        return 2 * atan2(sqrt(h), sqrt(max(0, 1 - h)))
    }

    private static func bearingRad(_ a: [Double], _ b: [Double]) -> Double {
        let la1 = rad(a[0]), la2 = rad(b[0]), dLon = rad(b[1] - a[1])
        return atan2(sin(dLon) * cos(la2), cos(la1) * sin(la2) - sin(la1) * cos(la2) * cos(dLon))
    }

    /// Great-circle distance between two [lat, lon] points, in nm.
    static func distanceNm(_ a: [Double], _ b: [Double]) -> Double {
        angle(a, b) * earthNm
    }

    /// The first bearing from `a` to `b`, in degrees from north, 0 to 360.
    static func bearingDeg(_ a: [Double], _ b: [Double]) -> Double {
        mod(deg(bearingRad(a, b)), 360)
    }

    /// The point `nm` from `a` along the great circle that leaves it at
    /// `bearing`.
    static func destination(from a: [Double], bearing: Double, nm: Double) -> [Double] {
        let la1 = rad(a[0]), lo1 = rad(a[1]), b = rad(bearing), d = nm / earthNm
        let la2 = asin(clamp(sin(la1) * cos(d) + cos(la1) * sin(d) * cos(b)))
        let lo2 = lo1 + atan2(sin(b) * sin(d) * cos(la1), cos(d) - sin(la1) * sin(la2))
        return [deg(la2), mod(deg(lo2) + 540, 360) - 180]
    }

    /// The point `nm` from `a` on the way to `b`, never past `b`.
    static func toward(_ a: [Double], _ b: [Double], nm: Double) -> [Double] {
        destination(from: a, bearing: bearingDeg(a, b), nm: min(nm, distanceNm(a, b)))
    }

    /// How far a track is off a bearing, 0 to 180.
    static func off(_ track: Double, _ bearing: Double) -> Double {
        abs(mod(track - bearing + 180, 360) - 180)
    }

    /// The distance from `p` to the great-circle segment from `a` to `b`
    /// (to the nearer end when `p` is beyond either).
    static func segmentDistanceNm(from p: [Double], _ a: [Double], _ b: [Double]) -> Double {
        let d13 = angle(a, p), d12 = angle(a, b)
        if d12 <= 1e-9 { return d13 * earthNm }
        let dt = bearingRad(a, p) - bearingRad(a, b)
        if cos(dt) < 0 { return d13 * earthNm }
        let xt = asin(clamp(sin(d13) * sin(dt)))
        let along = acos(clamp(cos(d13) / max(1e-12, cos(xt))))
        if along > d12 { return angle(b, p) * earthNm }
        return abs(xt) * earthNm
    }

    /// 00:00 of the watch's day where the flight leaves (or arrives, for an
    /// arrival date), with longitude standing in for the time zone. Nothing
    /// without a date and that airport's position.
    static func dayT0(_ watch: Watch) -> Int? {
        let x = watch.target.dateIs == .arrival ? watch.matched?.destinationPos : watch.matched?.originPos
        guard let start = watch.target.date.flatMap(WatchRules.dayStart), let x = place(x) else { return nil }
        return start - round(x[1] * 240)
    }

    /// A [lat, lon] that is one: two numbers. Anything else is no place.
    static func place(_ p: [Double]?) -> [Double]? {
        guard let p, p.count == 2, p[0].isFinite, p[1].isFinite else { return nil }
        return p
    }

    private static func position(_ a: WatchAircraft) -> [Double]? {
        guard let lat = a.lat, let lon = a.lon, lat.isFinite, lon.isFinite else { return nil }
        return [lat, lon]
    }

    private static func hex(of m: Watch.Matched?) -> String? {
        guard let h = m?.hex, !h.isEmpty else { return nil }
        return h
    }

    /// Whether an aircraft may not be watched by this watch (hidden, or in
    /// a private category).
    static func refused(_ watch: Watch, _ aircraft: WatchAircraft, groups: NotableGroups) -> Bool {
        WatchRules.refusal(target: watch.target, dbFlags: aircraft.dbFlags, rarePrivate: aircraft.isPrivate,
                           category: aircraft.category, groups: groups) != nil
    }

    /// A frame brought down to one aircraft for an address (section 4 of
    /// the spec): the one with the newest position, and for an aircraft
    /// watch only those that carry a radar's labels. Addresses are read in
    /// lower case, and come back in the order they first came. `refused`
    /// holds the address of every aircraft any of whose records is refused.
    static func oneEach(_ watch: Watch, _ aircraft: [WatchAircraft], labelledOnly: Bool = false,
                        groups: NotableGroups) -> (aircraft: [WatchAircraft], refused: Set<String>) {
        var order: [String] = [], best: [String: WatchAircraft] = [:], bad: Set<String> = []
        for var a in aircraft where a.labelled || !labelledOnly {
            a.hex = unspaced(a.hex).lowercased()
            if refused(watch, a, groups: groups) { bad.insert(a.hex) }
            guard let held = best[a.hex] else {
                order.append(a.hex)
                best[a.hex] = a
                continue
            }
            if position(a) != nil, position(held) == nil || a.at > held.at { best[a.hex] = a }
        }
        return (order.compactMap { best[$0] }, bad)
    }

    /// Which of these aircraft is a flight watch's flight (section 3 of the
    /// spec). Never by the callsign alone.
    static func candidates(_ watch: Watch, among: [WatchAircraft], groups: NotableGroups, now: Int) -> Found {
        let frame = oneEach(watch, among, groups: groups)
        return candidates(watch, among: frame.aircraft, refused: frame.refused, now: now)
    }

    /// The schedule's departure and arrival (each the revised time, else the
    /// scheduled one), when they are what a flight watch is matched and
    /// looked for by (section 14 of the spec): it has a schedule with both
    /// times, the arrival is not before the departure, and its origin and
    /// destination are known.
    static func scheduleTimes(_ watch: Watch) -> (dep: Int, arr: Int)? {
        guard watch.target.kind == .flight, let s = watch.schedule,
              let dep = s.from.revised ?? s.from.sched, let arr = s.to.revised ?? s.to.sched, arr >= dep,
              place(watch.matched?.originPos) != nil, place(watch.matched?.destinationPos) != nil else { return nil }
        return (dep, arr)
    }

    /// Whether a flight watch's schedule says the flight is cancelled.
    static func cancelled(_ watch: Watch) -> Bool {
        watch.target.kind == .flight && watch.schedule?.status == "cancelled"
    }

    /// The same, for a frame that already holds one aircraft for an address.
    private static func candidates(_ watch: Watch, among: [WatchAircraft], refused: Set<String>, now: Int) -> Found {
        let m = watch.matched
        let origin = place(m?.originPos)
        // A cancelled flight has no candidates at all.
        guard watch.target.kind == .flight, !cancelled(watch) else { return .none }
        let wanted = watch.target.callsign.flatMap { $0.isEmpty ? nil : normalCallsign($0) }
        // With the schedule's times the date is not read: the schedule says
        // which day it is (section 14).
        let times = scheduleTimes(watch)
        let start = watch.target.date.flatMap(WatchRules.dayStart)
        // Only the watch's own callsign picks an aircraft: nothing of the
        // schedule ever does (section 14).
        guard let wanted, times != nil || start != nil,
              let dest = place(m?.destinationPos) else { return .none }
        let arrival = watch.target.dateIs == .arrival
        let rejected = Set(m?.rejected ?? [])
        // each candidate's address, and why the person would be asked about
        // it alone
        var found: [(hex: String, doubt: Doubt?)] = []
        for a in among {
            let shows = a.flight.map { !$0.isEmpty && same(normalCallsign($0), wanted) } ?? false
            guard !refused.contains(a.hex), shows, !rejected.contains(a.hex),
                  let p = position(a), now - a.at <= matchStaleS else { continue }
            guard let origin else {
                // only the destination is known
                guard let start, !a.ground, let track = a.track, off(track, bearingDeg(p, dest)) <= matchHeadingDeg,
                      now >= start - matchBeforeS, now <= start + matchAfterS else { continue }
                found.append((a.hex, .noOrigin))
                continue
            }
            enum How { case ground, leaving, enRoute }
            let how: How
            if distanceNm(p, origin) <= matchOriginNm {
                if a.ground {
                    how = .ground
                } else {
                    // descending into the origin: arriving there on an earlier flight
                    if let v = a.vrate, v <= approachDescentFpm { continue }
                    how = .leaving
                }
            } else {
                guard !a.ground, let track = a.track, segmentDistanceNm(from: p, origin, dest) <= matchRouteNm,
                      off(track, bearingDeg(p, dest)) <= matchHeadingDeg else { continue }
                how = .enRoute
            }
            var doubt: Doubt?
            if let times {
                // By the flight's own times; no edge doubt.
                if how == .enRoute {
                    guard a.at >= times.dep - departSlackS, a.at <= times.arr + departLateS else { continue }
                } else {
                    guard now >= times.dep - groundEarlyS, now <= times.dep + departLateS else { continue }
                }
            } else {
                guard let t0 = dayT0(watch) else { continue }
                let speed = a.gs.flatMap { $0 >= estimateMinGsKt ? $0 : nil } ?? matchCruiseKt
                let t: Int
                if arrival {
                    t = how == .ground
                        ? now + round(distanceNm(origin, dest) / matchCruiseKt * 3600)
                        : a.at + (eta(from: p, gs: speed, destination: dest) ?? 0)
                } else {
                    t = how == .enRoute ? a.at - round(distanceNm(origin, p) / matchCruiseKt * 3600) : now
                }
                let first = t0 - departSlackS - (how == .ground && !arrival ? groundEarlyS : 0)
                guard t >= first, t <= t0 + 86_400 + departLateS else { continue }
                if t < t0 + edgeInsideS || t > t0 + 86_400 - edgeInsideS { doubt = .edge }
            }
            if doubt == nil, how == .leaving, (a.vrate ?? -.infinity) < matchClimbFpm {
                doubt = .unclear
            }
            found.append((a.hex, doubt))
        }
        guard let one = found.first else { return .none }
        if found.count > 1 { return .doubtful(found.map(\.hex), .several) }
        if let doubt = one.doubt { return .doubtful([one.hex], doubt) }
        return .match(one.hex)
    }

    /// What one frame worked out.
    struct Step: Equatable {
        /// The watch, with `matched` brought up to date.
        var watch: Watch
        /// For a flight watch with no aircraft yet.
        var found: Found
        /// An aircraft watch whose aircraft can no longer be watched.
        var remove: Bool
        /// [lat, lon], when the state is estimated or lost.
        var estimate: [Double]?
        /// Seconds to arrival.
        var etaS: Int?
        /// Distance left to the destination, in nm.
        var leftNm: Double?
        /// Whether the dashed path to the destination is drawn.
        var pathShown: Bool
        /// The moments reached in this frame that the watch wants and that
        /// are to be told.
        var alerts: [Watch.Fired]

        init(watch: Watch, found: Found = .none, remove: Bool = false, estimate: [Double]? = nil,
             etaS: Int? = nil, leftNm: Double? = nil, pathShown: Bool = false, alerts: [Watch.Fired] = []) {
            self.watch = watch; self.found = found; self.remove = remove; self.estimate = estimate
            self.etaS = etaS; self.leftNm = leftNm; self.pathShown = pathShown; self.alerts = alerts
        }
    }

    /// One frame: match if needed, then state, estimate and moments. An
    /// empty aircraft list is silence.
    static func step(_ watch: Watch, aircraft: [WatchAircraft], places: WatchPlaces,
                     groups: NotableGroups, now: Int) -> Step {
        switch watch.target.kind {
        case .flight: return flightStep(watch, aircraft: aircraft, groups: groups, now: now)
        case .aircraft: return aircraftStep(watch, aircraft: aircraft, places: places, groups: groups, now: now)
        case .type, .group: return Step(watch: watch)
        }
    }

    /// A position as the watch keeps it.
    private static func heard(_ a: WatchAircraft, at p: [Double]) -> Watch.Heard {
        Watch.Heard(lat: p[0], lon: p[1], altFt: a.altFt, ground: a.ground, gs: a.gs, track: a.track,
                    vrate: a.vrate, callsign: a.flight.flatMap { $0.isEmpty ? nil : normalCallsign($0) },
                    at: a.at, antenna: a.antenna)
    }

    private static func flightStep(_ watch: Watch, aircraft all: [WatchAircraft], groups: NotableGroups, now: Int) -> Step {
        var w = watch
        guard var m = w.matched else { return Step(watch: w) }
        // one aircraft for an address, and which of them may not be watched
        let (aircraft, bad) = oneEach(watch, all, groups: groups)
        // A refused aircraft leaves no trace, not even among those turned down.
        if let rejected = m.rejected, !rejected.isEmpty {
            let kept = rejected.filter { !bad.contains($0) }
            m.rejected = kept.isEmpty ? nil : kept
            w.matched = m
        }
        // Its own aircraft turned out hidden or private: back to the route
        // alone, whether or not the flight has ended. The file keeps no
        // trace of an aircraft that may not be watched.
        if let address = hex(of: m), bad.contains(address) {
            w.matched = routeAlone(m)
            return Step(watch: w)
        }
        if m.state == .landed || m.over == true { return Step(watch: w) }
        let origin = place(m.originPos), dest = place(m.destinationPos)
        var out = Step(watch: w)
        // What this frame reaches, and whether each is to be told.
        var fresh: [(fired: Watch.Fired, tell: Bool)] = []

        func reached(_ moment: Watch.Moment) -> Bool {
            (m.fired ?? []).contains { $0.moment == moment } || fresh.contains { $0.fired.moment == moment }
        }
        func reach(_ fired: Watch.Fired, tell: Bool = true) {
            guard !reached(fired.moment) else { return }
            fresh.append((fired, tell))
        }
        func done() -> Step {
            // Recorded and told in the one order: took off, heard, approach, landed.
            let order = Watch.Moment.allCases
            let sorted = fresh.sorted { (order.firstIndex(of: $0.fired.moment) ?? 0) < (order.firstIndex(of: $1.fired.moment) ?? 0) }
            if !sorted.isEmpty { m.fired = (m.fired ?? []) + sorted.map(\.fired) }
            w.matched = m
            out.watch = w
            out.alerts = sorted.filter { $0.tell && w.moments.contains($0.fired.moment) }.map(\.fired)
            return out
        }

        if hex(of: m) == nil {
            out.found = candidates(w, among: aircraft, refused: bad, now: now)
            guard case .match(let address) = out.found, let a = aircraft.first(where: { $0.hex == address }) else {
                return out
            }
            m.hex = a.hex
            if let reg = a.reg, !reg.isEmpty { m.reg = reg }
            m.callsign = a.flight.flatMap { $0.isEmpty ? nil : normalCallsign($0) }
            m.firstMatchedAt = now
            m.state = .waiting
        }
        // The record with its address: the newest position when a frame has several.
        var record = aircraft.filter { $0.hex == m.hex && position($0) != nil }.max { $0.at < $1.at }
        let prev = m.last
        if let r = record, position(r) == nil || (prev.map { r.at <= $0.at } ?? false) { record = nil }
        var state = m.state ?? .waiting

        if let r = record, let p = position(r) {
            // It has not flown as this flight, and it is flying as another:
            // it is not the flight's aircraft. Back to the route alone.
            if !r.ground, m.airborneAt == nil, let showing = r.flight, !showing.isEmpty,
               let matchedAs = m.callsign, !matchedAs.isEmpty,
               !same(normalCallsign(showing), normalCallsign(matchedAs)) {
                w.matched = routeAlone(m)
                return Step(watch: w)
            }
            let gap = prev.map { r.at - $0.at }
            let prevEta = prev.flatMap { $0.ground ? nil : eta(from: [$0.lat, $0.lon], gs: $0.gs, destination: dest) }
            // Over: the flight had time to arrive and be gone, and this is its next one.
            if let dest, let prev, let gap, let prevEta, m.airborneAt != nil,
               r.at > due(m, prev, flying: prevEta) + lostAfterS {
                let other = r.flight.flatMap { f in prev.callsign.map { !f.isEmpty && !$0.isEmpty && !same(normalCallsign(f), normalCallsign($0)) } } ?? false
                let away = !r.ground && distanceNm(p, dest) > turnedAwayOutsideNm
                    && (r.track.map { off($0, bearingDeg(p, dest)) > turnedAwayDeg } ?? false)
                let down = r.ground && distanceNm(p, dest) > landedNm
                if other || away || down {
                    m.over = true
                    m.state = .probablyLanded
                    if !reached(.landed) {
                        let at = due(m, prev, flying: prevEta)
                        m.landedAt = at
                        reach(Watch.Fired(moment: .landed, at: at, certain: false, timeEstimated: true))
                    }
                    return done()
                }
            }
            let wasAirborne = m.airborneAt != nil
            let prevDue = prev.flatMap { last in prevEta.map { due(m, last, flying: $0) } }
            // An alert may know of something later than this position.
            let behind = m.lastSeenAt.map { r.at < $0 } ?? false
            let beforeLanding = state == .probablyLanded && (m.landedAt.map { r.at <= $0 } ?? false)
            m.last = heard(r, at: p)
            m.lastSeenAt = max(m.lastSeenAt ?? r.at, r.at)
            if let dest, distanceNm(p, dest) > turnedAwayOutsideNm {
                if let track = r.track, off(track, bearingDeg(p, dest)) > turnedAwayDeg {
                    if m.awaySince == nil { m.awaySince = r.at }
                } else {
                    m.awaySince = nil
                }
            }
            if r.ground, let off = m.airborneAt, off > r.at {
                // still at its gate: it has taken off since
            } else if r.ground {
                let atDest = dest.map { distanceNm(p, $0) <= landedNm } ?? false
                if atDest, wasAirborne || origin.map({ distanceNm(p, $0) > landedNm }) ?? true {
                    state = .landed
                    if !reached(.landed) || m.landedAt == nil {
                        var landing = Watch.Fired(moment: .landed, at: r.at, certain: true)
                        if gap.map({ $0 > landedSeenS }) ?? true {
                            // not seen: no later than it should have arrived
                            landing.at = prevDue.map { min(r.at, $0) } ?? r.at
                            landing.timeEstimated = true
                        }
                        m.landedAt = landing.at
                        // told too soon: this one takes its place, untold
                        if let i = m.fired?.firstIndex(where: { $0.moment == .landed }) { m.fired?[i] = landing } else { reach(landing) }
                    }
                } else if wasAirborne {
                    m.elsewhere = true
                    // heard again: nothing about it is an estimate any more
                    if state == .estimated || state == .lost { state = .airborne }
                } else {
                    state = .waiting
                }
            } else {
                if !wasAirborne {
                    m.airborneAt = r.at
                    if let origin {
                        let out = distanceNm(origin, p)
                        if out <= tookOffNm {
                            reach(Watch.Fired(moment: .tookOff, at: r.at))
                        } else {
                            let at = r.at - round(out / matchCruiseKt * 3600)
                            reach(Watch.Fired(moment: .tookOff, at: at, timeEstimated: true), tell: now - at <= tookOffLateS)
                        }
                    }
                }
                m.elsewhere = nil
                // before it landed it was in the air: that is nothing new
                if !beforeLanding {
                    if state == .probablyLanded || state == .lost { m.landedAt = nil }
                    let near = dest.map { distanceNm(p, $0) <= approachNm } ?? false
                    let descending = r.vrate.map { $0 <= approachDescentFpm } ?? false
                    state = (behind && state == .approach) || (near && (descending || state == .approach)) ? .approach : .airborne
                }
            }
            if r.antenna { reach(Watch.Fired(moment: .heard, at: r.at)) }
            if state == .approach {
                reach(Watch.Fired(moment: .approach, at: r.at, etaS: eta(from: p, gs: r.gs, destination: dest)))
            }
            m.state = state
            if !r.ground, state != .probablyLanded { out.etaS = eta(from: p, gs: r.gs, destination: dest) }
            out.leftNm = dest.map { distanceNm(p, $0) }
        } else if state == .probablyLanded, let landed = m.landedAt, prev.map({ landed >= $0.at }) ?? true {
            // silence is what a landed flight does
        } else if state == .airborne || state == .approach, m.elsewhere != true, prev?.ground ?? true {
            // In the air by an alert's word alone, and where is not known:
            // no estimate, but it does not fly for ever.
            var due = [m.lastSeenAt, m.airborneAt].compactMap { $0 }.max() ?? now
            if state == .airborne, let off = m.airborneAt, let origin, let dest {
                due = max(due, off + round(distanceNm(origin, dest) / matchCruiseKt * 3600))
            }
            if now > due + lostAfterS { m.state = .lost }
        } else if let prev, let seen = m.lastSeenAt, !prev.ground, now - seen > estimateAfterS {
            let silence = now - seen
            let from = [prev.lat, prev.lon]
            let left = eta(from: from, gs: prev.gs, destination: dest)
            var arriving = false
            if let dest, let gs = prev.gs {
                arriving = distanceNm(from, dest) <= probablyLandedNm && gs < probablyLandedGsKt
                    && ((prev.vrate.map { $0 <= approachDescentFpm } ?? false) || reached(.approach))
            }
            // Lost this low it was about to touch down. Lost higher it may be
            // flying its way around to the runway: that takes a longer silence.
            let low = prev.altFt.map { $0 <= probablyLandedAltFt } ?? false
            if arriving, silence >= (low ? probablyLandedAfterS : probablyLandedHighAfterS) {
                state = .probablyLanded
                // later than the last position: an alert dated by that very
                // second is not news to a phone that heard it too
                let at = m.landedAt ?? max(seen + 1, low ? 0 : due(m, prev, flying: left))
                m.landedAt = at
                if !reached(.landed) { reach(Watch.Fired(moment: .landed, at: at, certain: false)) }
            } else if now <= due(m, prev, flying: left) + lostAfterS {
                state = .estimated
            } else {
                state = .lost
            }
            m.state = state
            if state == .estimated || state == .lost {
                let e = estimate(last: prev, destination: dest, turnedAway: turnedAway(m), now: now)
                out.estimate = e
                // from the position it was worked out from: an alert from the
                // radar (applying) can put lastSeenAt later than that
                out.etaS = left.map { max(0, $0 - (now - prev.at)) }
                out.leftNm = dest.map { distanceNm(e, $0) }
            }
        }
        out.pathShown = dest != nil && m.routeUnconfirmed != true && !turnedAway(m)
            && (m.state == .airborne || m.state == .estimated || m.state == .approach)
        return done()
    }

    /// When a flight last heard at `last`, with `flying` seconds to go,
    /// should be down. An alert from the radar (applying) can put lastSeenAt
    /// later than `last`; it is never down before that.
    private static func due(_ m: Watch.Matched, _ last: Watch.Heard, flying: Int?) -> Int {
        let due = last.at + (flying ?? 0)
        return max(due, m.lastSeenAt ?? due)
    }

    /// What is left of a match when its aircraft is dropped: the route,
    /// and the aircraft the person turned down.
    private static func routeAlone(_ m: Watch.Matched) -> Watch.Matched {
        var bare = Watch.Matched(origin: m.origin, destination: m.destination)
        bare.originPos = m.originPos
        bare.destinationPos = m.destinationPos
        bare.routeUnconfirmed = m.routeUnconfirmed
        bare.rejected = m.rejected
        return bare
    }

    /// An aircraft watch: `near`, once a visit. Only a record with a
    /// radar's own labels is ever its aircraft.
    private static func aircraftStep(_ watch: Watch, aircraft all: [WatchAircraft], places: WatchPlaces,
                                     groups: NotableGroups, now: Int) -> Step {
        var out = Step(watch: watch)
        let address = unspaced(watch.target.hex ?? "").lowercased()
        let (aircraft, bad) = oneEach(watch, all, labelledOnly: true, groups: groups)
        guard !address.isEmpty, let r = aircraft.first(where: { $0.hex == address }) else { return out }
        if bad.contains(address) {
            out.remove = true
            return out
        }
        let here: [Double]?
        switch watch.place.kind {
        case .radar: here = place(places.radar)
        case .me: here = place(places.me)
        case .saved, .open: here = nil
        }
        guard let here, let p = position(r), now - r.at <= matchStaleS,
              distanceNm(p, here) <= watch.place.nm ?? nearDefaultNm else { return out }
        var m = watch.matched ?? Watch.Matched()
        // the visit an alert has told of goes on: its entry has no count
        let told = m.fired?.first { $0.moment == .near && $0.visit == nil && $0.at == m.nearAt }
        let goesOn = told.map { r.at >= $0.at && r.at - $0.at <= nearAlertKeepS } ?? false
        if !goesOn, m.nearAt.map({ r.at - $0 >= nearRearmS }) ?? true {
            let visit = (m.visit ?? 0) + 1
            let fired = Watch.Fired(moment: .near, at: r.at, visit: visit)
            m.visit = visit
            m.fired = [fired]
            if watch.moments.contains(.near) { out.alerts = [fired] }
        }
        m.nearAt = max(m.nearAt ?? r.at, r.at)
        out.watch.matched = m
        return out
    }

    /// Seconds from a position to the destination at this speed, slowing
    /// over the last 40 nm. Nothing without a destination, without a speed,
    /// or below ESTIMATE_MIN_GS_KT.
    static func eta(from: [Double], gs: Double?, destination: [Double]?) -> Int? {
        guard let destination = place(destination), let gs, gs >= estimateMinGsKt else { return nil }
        let left = distanceNm(from, destination)
        let hours = max(0, left - etaSlowNm) / gs
            + (min(left, etaSlowNm) - min(left, etaFinalNm)) / min(gs, etaSlowKt)
            + min(left, etaFinalNm) / min(gs, etaFinalKt)
        return round(hours * 3600)
    }

    /// The distance flown in `dt` seconds with `leftNm` to go, by the same
    /// speed bands as `eta`; never more than `leftNm`.
    static func covered(leftNm: Double, gs: Double, dt: Int) -> Double {
        guard gs > 0, dt > 0, leftNm > 0 else { return 0 }
        var left = leftNm, hours = Double(dt) / 3600, flown = 0.0
        for (until, speed) in [(etaSlowNm, gs), (etaFinalNm, min(gs, etaSlowKt)), (0.0, min(gs, etaFinalKt))] {
            let band = left - until
            if band <= 0 { continue }
            let need = band / speed
            if hours < need { return min(leftNm, flown + speed * hours) }
            flown += band
            left -= band
            hours -= need
        }
        return min(leftNm, flown)
    }

    /// Whether the watch's aircraft has been heading away from its
    /// destination for TURNED_AWAY_S.
    static func turnedAway(_ watch: Watch) -> Bool {
        watch.matched.map(turnedAway) ?? false
    }

    private static func turnedAway(_ m: Watch.Matched) -> Bool {
        guard let last = m.last, let since = m.awaySince else { return false }
        return last.at - since >= turnedAwayS
    }

    /// Where an aircraft last heard at `last` should be at `now`.
    static func estimate(last: Watch.Heard, destination: [Double]?, turnedAway: Bool, now: Int) -> [Double] {
        let p = [last.lat, last.lon]
        let dt = now - last.at
        guard let track = last.track, let gs = last.gs, gs >= estimateMinGsKt else { return p }
        guard let dest = place(destination), !turnedAway else {
            return WatchMatch.destination(from: p, bearing: track, nm: gs * Double(max(0, min(dt, estimateNoDestMaxS))) / 3600)
        }
        let flown = covered(leftNm: distanceNm(p, dest), gs: gs, dt: dt)
        // first along the track it was on, then bending to the destination
        let straight = min(flown, gs * Double(estimateBendS) / 3600)
        let bend = WatchMatch.destination(from: p, bearing: track, nm: straight)
        return toward(bend, dest, nm: flown - straight)
    }

    /// Points along the great circle from one place to another, both ends
    /// included, `stepNm` apart.
    static func path(from: [Double], to: [Double], stepNm: Double = 20) -> [[Double]] {
        let whole = distanceNm(from, to)
        guard stepNm > 0, whole > stepNm else { return [from, to] }
        let bearing = bearingDeg(from, to)
        var points = [from]
        var d = stepNm
        while d < whole - 1e-6 {
            points.append(destination(from: from, bearing: bearing, nm: d))
            d += stepNm
        }
        points.append(to)
        return points
    }

    /// The once-only key of a moment (#156): the first 16 bytes of the HMAC
    /// of the watch's secret and the moment, in base64url without padding.
    /// One moment of one aircraft for one watch has one key, on the phone
    /// and on the radar alike. `at` is the moment's time, and counts for
    /// `near` alone, by its hour. `hmac` is HMAC-SHA256 (key, message),
    /// passed in so that this file needs nothing but Foundation.
    static func momentKey(secret: Data, moment: Watch.Moment, hex: String, at: Int, hmac: (Data, Data) -> Data) -> String {
        var message = momentKeyPrefix + moment.rawValue + ":" + address(hex)
        if moment == .near { message += ":\(Int((Double(at) / 3600).rounded(.down)))" }
        return hmac(secret, Data(message.utf8)).prefix(16).base64EncodedString()
            .replacingOccurrences(of: "+", with: "-")
            .replacingOccurrences(of: "/", with: "_")
            .replacingOccurrences(of: "=", with: "")
    }

    /// An aircraft's address as it is compared: lower case, no spaces.
    private static func address(_ s: String?) -> String { unspaced(s ?? "").lowercased() }

    /// What an alert from the radar says, as far as the rules need it.
    struct Alert: Equatable {
        /// The once-only key it came with.
        var key: String
        var watch: UUID
        var moment: Watch.Moment
        var at: Int
        var hex: String
        var reg: String? = nil
        var callsign: String? = nil
        /// Landed only.
        var certain: Bool? = nil
        var timeEstimated: Bool? = nil
        /// Approach only.
        var etaS: Int? = nil
    }

    /// The phone's own copy of the watch, brought up to date by an alert
    /// from the radar (docs/watch-rules.md, section 6). Nothing when the
    /// alert is not for it: the watch was edited since, or this is not its
    /// aircraft. Applying one twice changes nothing more. Several go in
    /// oldest first.
    static func applying(_ alert: Alert, to watch: Watch, hmac: (Data, Data) -> Data) -> Watch? {
        let hex = address(alert.hex), at = alert.at, moment = alert.moment
        guard alert.watch == watch.id, !hex.isEmpty,
              moment == .near ? watch.target.kind == .aircraft || watch.target.kind == .type : watch.target.kind == .flight,
              momentKey(secret: watch.secret, moment: moment, hex: hex, at: at, hmac: hmac) == alert.key else { return nil }
        var out = watch
        var m = watch.matched ?? Watch.Matched()

        if moment == .near {
            // A type, or a tail number whose address isn't known, was added
            // at the radar: which aircraft it is, is the radar's word, and
            // the key's.
            guard watch.target.kind == .type || ["", hex].contains(address(watch.target.hex)) else { return nil }
            let told = (m.fired ?? []).contains { $0.moment == .near }
            if !told || (m.nearAt.map { at > $0 } ?? true) {
                m.fired = [Watch.Fired(moment: .near, at: at)]       // only the newest is kept; no visit: it is an alert's
            }
            m.nearAt = max(m.nearAt ?? at, at)
            out.matched = m
            return out
        }

        let mine = address(m.hex)
        guard !(m.rejected ?? []).contains(where: { address($0) == hex }), mine.isEmpty || mine == hex else { return nil }
        if mine.isEmpty {
            m.hex = hex
            m.firstMatchedAt = at
            if let reg = alert.reg, !reg.isEmpty { m.reg = reg }
            if let callsign = alert.callsign, !callsign.isEmpty { m.callsign = normalCallsign(callsign) }
        }

        let state = m.state ?? .waiting
        var fired = m.fired ?? []
        let old = fired.firstIndex { $0.moment == moment }
        let landedAt = m.landedAt
        let newer = m.lastSeenAt.map { at > $0 } ?? true
        let sure = state == .landed || (moment == .landed && old.map { fired[$0].certain == true } ?? false)
        let certain = alert.certain == true
        let workedOut = alert.timeEstimated == true

        var entry = Watch.Fired(moment: moment, at: at)
        if moment == .landed { entry.certain = certain }
        if workedOut { entry.timeEstimated = true }
        if moment == .approach { entry.etaS = alert.etaS }
        if let old {
            if moment == .landed, certain, !sure { fired[old] = entry }
        } else {
            fired.append(entry)
        }
        m.fired = fired

        if moment == .landed {
            if certain, !sure {
                m.state = .landed
                m.landedAt = at
            } else if !certain, !sure, m.over != true, m.lastSeenAt.map({ at >= $0 }) ?? true, !(state == .probablyLanded && landedAt != nil) {
                m.state = .probablyLanded
                m.landedAt = at
            }
        } else {
            // `heard` may have been on the ground: it says nothing of flying.
            if moment != .heard, m.airborneAt == nil { m.airborneAt = at }
            if newer, landedAt.map({ at > $0 }) ?? true, state != .landed, m.over != true {
                if moment != .heard {
                    m.state = moment == .approach ? .approach : .airborne
                    m.landedAt = nil
                    m.elsewhere = nil
                } else if state == .estimated || state == .lost {
                    m.state = .airborne
                }
            }
        }
        // The time of a position that was heard, never one worked out.
        if newer, !workedOut, moment != .landed || certain { m.lastSeenAt = at }
        out.matched = m
        return out
    }
}

// ---- where to look for a flight (#164) ------------------------------------------

enum WatchSearch {
    static let searchStepNm = 250.0
    static let searchRouteMax = 10
    static let searchLostNm = 150.0
    static let searchAfterS = 64_800
    static let searchGroundAfterS = 900

    /// One place to ask the network about, and why: "origin", "destination",
    /// "route", "last", "estimate", "ahead" or "behind". The exact point;
    /// whoever asks rounds it to the relay's half degree.
    struct Area: Equatable {
        var lat: Double
        var lon: Double
        var why: String

        init(lat: Double, lon: Double, why: String) {
            self.lat = lat; self.lon = lon; self.why = why
        }
    }

    /// The time a flight watch is looked for in: by its schedule's times
    /// when it has them, never for a cancelled flight. Nothing for a watch
    /// with no route, and for every other kind.
    static func window(_ watch: Watch) -> ClosedRange<Int>? {
        let m = watch.matched
        // A schedule's own times come first; a cancelled flight is never
        // looked for (section 14 of the spec).
        if WatchMatch.cancelled(watch) { return nil }
        if let times = WatchMatch.scheduleTimes(watch) {
            let first = times.dep - WatchMatch.groundEarlyS - 3_600, last = times.arr + WatchMatch.departLateS
            return first <= last ? first...last : nil
        }
        guard watch.target.kind == .flight, let start = watch.target.date.flatMap(WatchRules.dayStart),
              let dest = pair(m?.destinationPos) else { return nil }
        guard let origin = pair(m?.originPos) else {
            return (start - WatchMatch.matchBeforeS)...(start + WatchMatch.matchAfterS + searchAfterS)
        }
        guard let t0 = WatchMatch.dayT0(watch) else { return nil }
        let early = t0 - WatchMatch.departSlackS - WatchMatch.groundEarlyS
        let late = t0 + 86_400 + WatchMatch.departLateS
        if watch.target.dateIs == .arrival {
            return (early - WatchMatch.round(WatchMatch.distanceNm(origin, dest) / WatchMatch.matchCruiseKt * 3600))...late
        }
        return early...(late + searchAfterS)
    }

    private static func pair(_ p: [Double]?) -> [Double]? {
        guard let p, p.count == 2, p[0].isFinite, p[1].isFinite else { return nil }
        return p
    }

    private static func area(_ p: [Double], _ why: String) -> Area {
        Area(lat: p[0], lon: p[1], why: why)
    }

    /// Whether anything is asked about this watch at `now`: inside its
    /// time, and not landed or over.
    private static func open(_ watch: Watch, now: Int) -> Bool {
        guard let window = window(watch), window.contains(now), let m = watch.matched else { return false }
        return m.over != true && m.state != .landed && m.state != .probablyLanded
    }

    /// What is asked again and again: the origin while waiting, then where
    /// the aircraft was last heard or should be by now.
    static func waiting(_ watch: Watch, now: Int) -> [Area] {
        guard open(watch, now: now), let m = watch.matched else { return [] }
        let origin = pair(m.originPos), dest = pair(m.destinationPos)
        guard m.hex?.isEmpty == false else {
            return origin.map { [area($0, "origin")] } ?? []
        }
        guard let last = m.last else {
            // Known from an alert alone, and not heard here yet: it may be
            // anywhere on its way, or near its destination when on approach.
            guard let dest else { return [] }
            if m.state == .approach { return [area(dest, "destination")] }
            return once(from: origin, to: dest).flatMap { (origin.map { [area($0, "origin")] } ?? []) + [$0] }
        }
        let heard = [last.lat, last.lon]
        if last.ground {
            guard m.elsewhere != true, let origin else { return [area(heard, "last")] }
            guard now - last.at > searchGroundAfterS, let dest else { return [area(origin, "origin")] }
            // Not heard for a while: it may have left unheard. The origin
            // still, in turn with each area that is asked once.
            return once(from: origin, to: dest).flatMap { [area(origin, "origin"), $0] }
        }
        guard m.state == .estimated || m.state == .lost else { return [area(heard, "last")] }
        let away = WatchMatch.turnedAway(watch)
        let e = WatchMatch.estimate(last: last, destination: dest, turnedAway: away, now: now)
        if m.state == .estimated { return [area(e, "estimate")] }
        let ahead: [Double], behind: [Double]
        if let dest, !away {
            ahead = WatchMatch.toward(e, dest, nm: searchLostNm)
            // back the way it came: a lost flight's estimate has usually
            // reached the destination, where "away from it" has no direction
            behind = WatchMatch.toward(e, heard, nm: searchLostNm)
        } else if let track = last.track {
            ahead = WatchMatch.destination(from: e, bearing: track, nm: searchLostNm)
            behind = WatchMatch.destination(from: e, bearing: track + 180, nm: searchLostNm)
        } else {
            return [area(e, "estimate")]
        }
        return [area(e, "estimate"), area(ahead, "ahead"), area(behind, "behind")]
    }

    /// What is asked once, when a flight is added: the destination, then
    /// points along the route from the middle outward. Also for one known
    /// from an alert alone.
    static func firstLook(_ watch: Watch, now: Int) -> [Area] {
        guard open(watch, now: now), let m = watch.matched, m.hex?.isEmpty != false || m.last == nil,
              let dest = pair(m.destinationPos) else { return [] }
        if m.hex?.isEmpty == false, m.state == .approach { return [area(dest, "destination")] }
        return once(from: pair(m.originPos), to: dest)
    }

    /// The areas asked once: the destination, then points along the route
    /// from the middle outward.
    private static func once(from origin: [Double]?, to dest: [Double]) -> [Area] {
        var areas = [area(dest, "destination")]
        guard let origin else { return areas }
        let whole = WatchMatch.distanceNm(origin, dest)
        let n = max(0, min(searchRouteMax, Int((whole / searchStepNm).rounded(.up)) - 1))
        // from the middle outward; of two equally near, the one nearer the origin
        let middle = Double(n - 1) / 2
        let order = (0..<n).sorted {
            let a = abs(Double($0) - middle), b = abs(Double($1) - middle)
            return a != b ? a < b : $0 < $1
        }
        for i in order {
            areas.append(area(WatchMatch.toward(origin, dest, nm: whole * Double(i + 1) / Double(n + 1)), "route"))
        }
        return areas
    }
}

// ---- how often the network may be asked (#164) ----------------------------------

/// The pace of a phone's own questions about watched flights: a small
/// bucket, how often each flight is due, and a cap for the day. One for the
/// whole list. It holds no flight and no place: what the app keeps of it
/// between launches is the day and a count.
struct WatchBudget: Equatable {
    static let budgetMaxAgeS = 120
    static let budgetReachNm = 106.0
    static let budgetFirstLookEveryS = 30
    static let budgetLookAgainS = 600
    static let budgetBusyMinS = 300
    static let budgetQuotaMaxS = 3_600
    static let budgetFirstLookFreeS = 3_600
    static let budgetAgainBucket = 1
    // with a paired radar
    static let budgetRadarBucket = 3
    static let budgetRadarRefillS = 180
    static let budgetRadarDay = 120
    static let budgetRadarWaitingS = 600
    static let budgetRadarGroundS = 180
    static let budgetRadarAirborneS = 180
    static let budgetRadarEstimatedS = 300
    static let budgetRadarLostS = 600
    static let budgetRadarFirstLook = 6
    // with no radar
    static let budgetAloneBucket = 2
    static let budgetAloneRefillS = 360
    static let budgetAloneDay = 40
    static let budgetAloneWaitingS = 900
    static let budgetAloneGroundS = 360
    static let budgetAloneAirborneS = 360
    static let budgetAloneEstimatedS = 600
    static let budgetAloneLostS = 900
    static let budgetAloneFirstLook = 4

    /// The numbers that differ with and without a paired radar.
    struct Rates: Equatable {
        var bucket: Int
        var refillS: Int
        var dayCap: Int
        var waitingS: Int
        var groundS: Int
        var airborneS: Int
        var estimatedS: Int
        var lostS: Int
        var firstLook: Int
    }

    static func rates(radar: Bool) -> Rates {
        radar
            ? Rates(bucket: budgetRadarBucket, refillS: budgetRadarRefillS, dayCap: budgetRadarDay,
                    waitingS: budgetRadarWaitingS, groundS: budgetRadarGroundS, airborneS: budgetRadarAirborneS,
                    estimatedS: budgetRadarEstimatedS, lostS: budgetRadarLostS, firstLook: budgetRadarFirstLook)
            : Rates(bucket: budgetAloneBucket, refillS: budgetAloneRefillS, dayCap: budgetAloneDay,
                    waitingS: budgetAloneWaitingS, groundS: budgetAloneGroundS, airborneS: budgetAloneAirborneS,
                    estimatedS: budgetAloneEstimatedS, lostS: budgetAloneLostS, firstLook: budgetAloneFirstLook)
    }

    /// One question to ask now.
    struct Ask: Equatable {
        var watch: UUID
        var area: WatchSearch.Area
        /// One of the areas asked once, when the flight was added.
        var firstLook: Bool
    }

    /// How the relay turned a question down: "busy", or the month's
    /// allowance used up.
    enum Refusal: Equatable { case busy, quota }

    /// Whether the phone has a paired radar: the tracker sets it as that
    /// changes.
    var radar: Bool
    /// The UTC day (`now / 86,400`) the count is for, and the questions
    /// asked that day. Bare numbers: this is all that is kept between
    /// launches.
    private(set) var day: Int
    private(set) var used: Int
    /// When the last question that counted was asked: a bare time, kept
    /// with the count, so a relaunch refills the bucket from then.
    private(set) var last: Int?
    /// No question before this time (the relay said to wait).
    private(set) var quietUntil = 0
    /// The wait is for the month's allowance, not a busy moment.
    private(set) var quotaWait = false
    // The rest is only for as long as the app runs, and none of it is a
    // place: tokens, and which watch was asked about when.
    private var tokens: Int
    /// From when the next token is counted.
    private var since: Int
    private var asked: [UUID: Int] = [:]
    /// Which of a watch's areas is next.
    private var turn: [UUID: Int] = [:]
    private var first: [UUID: FirstLook] = [:]
    /// When the last first-look question was asked.
    private var firstAt: Int?

    /// When each first-look question that cost no token was asked: the
    /// few in any hour are for all watches together.
    private var freeAt: [Int] = []
    /// No free first-look question before this time.
    private var freeFrom = 0

    /// One watch's first look: the areas still to ask, and when it began.
    private struct FirstLook: Equatable {
        var left: [WatchSearch.Area]
        var began: Int
        var asked = 0
    }

    init(radar: Bool, now: Int, day: Int? = nil, used: Int = 0, last: Int? = nil) {
        self.radar = radar
        let today = now / 86_400
        let rates = Self.rates(radar: radar)
        self.day = day ?? today
        self.used = used
        self.tokens = rates.bucket
        self.since = now
        self.last = last
        settle(today)
        if let last {
            // Made again with the last question's time kept (the app was
            // started again): the bucket is as if it had been empty then,
            // and no question is free until an hour after it.
            let whole = last <= now ? (now - last) / rates.refillS : 0
            self.tokens = min(rates.bucket, whole)
            if self.tokens < rates.bucket, last <= now { self.since = last + whole * rates.refillS }
            self.freeFrom = (last <= now ? last : now) + Self.budgetFirstLookFreeS
        } else if self.used > 0 {
            // Made again on a day it has already asked, with no time kept:
            // no full bucket and no free questions a second time.
            self.tokens = min(self.tokens, Self.budgetAgainBucket)
            self.freeFrom = now + Self.budgetFirstLookFreeS
        }
    }

    /// The count is for a new day once the clock reaches one after its own.
    /// The day before its own (the clock was set back) is still its own, so
    /// moving the clock back and forth starts nothing again; a clock further
    /// back than that takes the count with it to its day.
    private mutating func settle(_ today: Int) {
        if today > day {
            day = today
            used = 0
        } else if today < day - 1 {
            day = today
        }
    }

    /// The day's cap is used up.
    func capReached(now: Int) -> Bool {
        now / 86_400 <= day && used >= Self.rates(radar: radar).dayCap
    }

    /// How long a watch waits between two questions.
    private func pace(_ watch: Watch, _ rates: Rates) -> Int {
        guard let m = watch.matched, m.hex?.isEmpty == false, let last = m.last else { return rates.waitingS }
        if last.ground { return rates.groundS }
        switch m.state {
        case .estimated: return rates.estimatedS
        case .lost: return rates.lostS
        default: return rates.airborneS
        }
    }

    /// The question to ask now, if one is due and allowed; it is counted as
    /// asked. `covered` says an area needs no question of its own (the
    /// view's question already holds it): it is then marked as asked, at no
    /// cost. Only flight watches are ever asked about.
    mutating func next(_ watches: [Watch], now: Int, covered: (WatchSearch.Area) -> Bool = { _ in false }) -> Ask? {
        let rates = Self.rates(radar: radar)
        let today = now / 86_400
        settle(today)
        if since > now { since = now }
        let back = (now - since) / rates.refillS
        if back > 0 {
            tokens += back
            since += back * rates.refillS
        }
        if tokens >= rates.bucket {
            tokens = rates.bucket
            since = now
        }
        if now >= quietUntil { quotaWait = false }
        if now < quietUntil || used >= rates.dayCap { return nil }
        let flights = watches.filter { $0.target.kind == .flight }
        // A first look is taken, and its time noted, the first time its list is not empty.
        for watch in flights where first[watch.id] == nil {
            let open = WatchSearch.firstLook(watch, now: now)
            if !open.isEmpty { first[watch.id] = FirstLook(left: open, began: now) }
        }

        // What is asked again and again: a watch with an aircraft first,
        // then the one asked about longest ago, then the first in the list.
        var due: [(rank: Int, at: Int, index: Int, areas: [WatchSearch.Area])] = []
        for (index, watch) in flights.enumerated() {
            let areas = WatchSearch.waiting(watch, now: now)
            if areas.isEmpty { continue }
            let at = asked[watch.id]
            if let at, now - at < pace(watch, rates) { continue }
            due.append((watch.matched?.hex?.isEmpty == false ? 0 : 1, at ?? Int.min, index, areas))
        }
        due.sort { ($0.rank, $0.at, $0.index) < ($1.rank, $1.at, $1.index) }
        for d in due {
            let id = flights[d.index].id
            let k = turn[id] ?? 0
            let area = d.areas[k % d.areas.count]
            if covered(area) {
                turn[id] = k + 1
                asked[id] = now
                continue
            }
            guard tokens >= 1 else { break }
            turn[id] = k + 1
            asked[id] = now
            tokens -= 1
            used += 1
            last = now
            return Ask(watch: id, area: area, firstLook: false)
        }

        // What is asked once.
        if let firstAt, now - firstAt < Self.budgetFirstLookEveryS { return nil }
        // Each flight's likeliest place before any one's next.
        let turns = flights.enumerated().sorted { (first[$0.element.id]?.asked ?? 0, $0.offset) < (first[$1.element.id]?.asked ?? 0, $1.offset) }
        for (_, watch) in turns {
            // Nothing more once it is found, has landed or its time is past.
            if WatchSearch.firstLook(watch, now: now).isEmpty { continue }
            guard var look = first[watch.id] else { continue }
            while let area = look.left.first, covered(area) { look.left.removeFirst() }
            first[watch.id] = look
            guard let area = look.left.first else { continue }
            // The first few in any hour cost no token, for all watches together.
            freeAt.removeAll { now - $0 >= Self.budgetFirstLookFreeS }
            if now >= freeFrom, freeAt.count < rates.firstLook {
                freeAt.append(now)
            } else if tokens >= 1 {
                tokens -= 1
            } else {
                return nil
            }
            look.left.removeFirst()
            look.asked += 1
            first[watch.id] = look
            firstAt = now
            used += 1
            last = now
            return Ask(watch: watch.id, area: area, firstLook: true)
        }
        return nil
    }

    /// The relay turned a watch's question down: every question waits.
    mutating func refused(_ why: Refusal, retryAfterS: Int?, now: Int) {
        // A time below 0 names no time.
        let named = retryAfterS.flatMap { $0 >= 0 ? $0 : nil }
        let wait: Int
        switch why {
        case .busy: wait = max(Self.budgetBusyMinS, named ?? 0)
        case .quota: wait = min(Self.budgetQuotaMaxS, max(Self.budgetBusyMinS, named ?? Self.budgetQuotaMaxS))
        }
        // A wait is never made shorter by a later no.
        guard now + wait >= quietUntil else { return }
        quietUntil = now + wait
        quotaWait = why == .quota
    }

    /// The person asked to look again: the flight's first look is run once
    /// more, its questions free only as far as the hour's few are left.
    /// False when its last one began less than BUDGET_LOOK_AGAIN_S ago.
    @discardableResult
    mutating func lookAgain(_ watch: UUID, now: Int) -> Bool {
        if let look = first[watch], now - look.began < Self.budgetLookAgainS { return false }
        first[watch] = nil
        return true
    }

    /// A watch was removed, or its match dropped: what was kept of its
    /// questions goes too. Its first look may then run again, but the
    /// hour's free questions do not come back with it.
    mutating func forget(_ watch: UUID) {
        asked[watch] = nil
        turn[watch] = nil
        first[watch] = nil
    }
}

// ---- a flight's own trail (#171) ------------------------------------------------

enum WatchTrail {
    static let trailMinS = 45
    static let trailGapS = 180
    static let trailMaxPoints = 2_000

    /// One kept position.
    struct Point: Equatable {
        var lat: Double
        var lon: Double
        /// Barometric feet; nothing on the ground or when unknown.
        var altFt: Double?
        var at: Int

        init(lat: Double, lon: Double, altFt: Double? = nil, at: Int) {
            self.lat = lat; self.lon = lon; self.altFt = altFt; self.at = at
        }
    }

    /// The trail with a heard position added, when it is TRAIL_MIN_S or
    /// more after the last one kept. Past TRAIL_MAX_POINTS the older half
    /// is thinned to every other point.
    static func adding(_ heard: Watch.Heard, to points: [Point]) -> [Point] {
        if let last = points.last, heard.at - last.at < trailMinS { return points }
        var out = points
        out.append(Point(lat: heard.lat, lon: heard.lon, altFt: heard.ground ? nil : heard.altFt, at: heard.at))
        return thinned(out)
    }

    /// The trail with what the radar heard of the flight while the app was
    /// closed. `heard`: positions under the flight's callsign, oldest first.
    /// `from`: the earliest this flight is known at; `to`: its landing, or
    /// now. One callsign can fly several legs in a day: one ends when it comes
    /// down, or is unheard for `legS`. The first that flies and ends at or
    /// after `from` is this flight, and none after it. A
    /// position goes in where no kept one is within TRAIL_MIN_S, on the
    /// ground only from `groundS` before the takeoff or before `from`.
    static func filling(_ points: [Point], heard: [Watch.Heard], from: Int, to: Int, groundS: Int, legS: Int) -> [Point] {
        var legs: [[Watch.Heard]] = [[]]
        for h in heard {
            if let last = legs[legs.count - 1].last, h.at - last.at > legS { legs.append([]) }
            legs[legs.count - 1].append(h)
            if h.ground, legs[legs.count - 1].contains(where: { !$0.ground }) { legs.append([]) }
        }
        var out = points
        for leg in legs {
            guard let last = leg.last, last.at >= from else { continue }
            // it stood at the gate, or taxied in from the leg before
            let off = leg.first { !$0.ground }?.at ?? from
            for h in leg where h.at <= to && !(h.ground && h.at < min(off, from) - groundS) {
                let i = out.firstIndex { $0.at > h.at } ?? out.count
                if i > 0, h.at - out[i - 1].at < trailMinS { continue }
                if i < out.count, out[i].at - h.at < trailMinS { continue }
                out.insert(Point(lat: h.lat, lon: h.lon, altFt: h.ground ? nil : h.altFt, at: h.at), at: i)
            }
            if leg.contains(where: { !$0.ground }) { break }
        }
        return thinned(out)
    }

    /// Past TRAIL_MAX_POINTS the older half keeps every other point.
    private static func thinned(_ points: [Point]) -> [Point] {
        var out = points
        while out.count > trailMaxPoints {
            let half = out.count / 2
            out = stride(from: 0, to: half, by: 2).map { out[$0] } + out[half...]
        }
        return out
    }

    /// The trail in runs to draw: a new run begins after any gap longer
    /// than TRAIL_GAP_S, and the map dashes the line between two runs.
    static func runs(_ points: [Point]) -> [[Point]] {
        var runs: [[Point]] = []
        for p in points {
            if let last = runs.last?.last, p.at - last.at <= trailGapS {
                runs[runs.count - 1].append(p)
            } else {
                runs.append([p])
            }
        }
        return runs
    }

    /// The trail as its file holds it:
    /// {"v":1,"points":[[lat,lon,altFt,at],...]}, positions to four
    /// decimals, a missing altitude as null.
    static func encode(_ points: [Point]) -> Data {
        func degrees(_ x: Double) -> String { "\((x * 10_000).rounded() / 10_000)" }
        let rows = points.filter { $0.lat.isFinite && $0.lon.isFinite }.map { p -> String in
            let alt = p.altFt.flatMap { $0.isFinite && abs($0) < 1e9 ? String(Int($0.rounded())) : nil } ?? "null"
            return "[\(degrees(p.lat)),\(degrees(p.lon)),\(alt),\(p.at)]"
        }
        return Data(("{\"v\":1,\"points\":[" + rows.joined(separator: ",") + "]}").utf8)
    }

    /// The points of a trail file; none when it cannot be read.
    static func decode(_ data: Data) -> [Point] {
        guard let file = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any],
              file["v"] as? Int == 1, let rows = file["points"] as? [[Any]] else { return [] }
        return rows.compactMap { row in
            guard row.count >= 4, let lat = row[0] as? Double, let lon = row[1] as? Double,
                  let at = row[3] as? Int else { return nil }
            return Point(lat: lat, lon: lon, altFt: row[2] as? Double, at: at)
        }
    }
}

// ---- reading a flight number (#163) ---------------------------------------------

enum WatchFlightNumber {
    enum Parsed: Equatable {
        /// What air traffic control calls it, as typed: three letters and
        /// the number.
        case callsign(String)
        /// An airline's two-character code and a number: one callsign for
        /// each airline with that code.
        case airline(iata: String, number: String, callsigns: [String])
        case unknownAirline(iata: String, number: String)
        case invalid
    }

    /// What was typed with its spaces and dashes removed, in upper case.
    private static func tidy(_ typed: String) -> String {
        WatchMatch.unspaced(typed, also: "-").uppercased()
    }

    /// An airline's two-character code at the start of a text: two letters,
    /// a letter and a digit, or a digit and a letter. Then the rest.
    private static func codeAndRest(_ text: String) -> (String, String)? {
        let chars = WatchMatch.scalars(text)
        guard chars.count > 2 else { return nil }
        let a = chars[0], b = chars[1]
        guard (WatchMatch.isLetter(a) && (WatchMatch.isLetter(b) || WatchMatch.isDigit(b)))
                || (WatchMatch.isDigit(a) && WatchMatch.isLetter(b)) else { return nil }
        return (String(chars.prefix(2)), String(chars.dropFirst(2)))
    }

    /// What a person typed, read as a flight. `iataToIcao` maps an
    /// airline's two-character code to the three letters its callsigns
    /// begin with.
    static func parse(_ typed: String, iataToIcao: [String: [String]]) -> Parsed {
        let text = tidy(typed)
        if let (letters, rest) = WatchMatch.lettersAndNumber(text) {
            let number = WatchMatch.withoutLeadingZeros(rest)
            return WatchMatch.isNumberShape(number) ? .callsign(letters + number) : .invalid
        }
        guard let (code, rest) = codeAndRest(text) else { return .invalid }
        // any zeros, then one to four digits and perhaps one letter
        var digits = WatchMatch.scalars(rest)
        var letter = ""
        if let last = digits.last, WatchMatch.isLetter(last) {
            letter = String(last)
            digits.removeLast()
        }
        guard !digits.isEmpty, digits.allSatisfy(WatchMatch.isDigit) else { return .invalid }
        let zeros = min(digits.prefix(while: WatchMatch.isZero).count, digits.count - 1)
        guard digits.count - zeros <= 4 else { return .invalid }
        let number = String(digits.dropFirst(zeros)) + letter
        guard let airlines = iataToIcao[code], !airlines.isEmpty else { return .unknownAirline(iata: code, number: number) }
        return .airline(iata: code, number: number, callsigns: airlines.map { $0 + number })
    }

    /// A flight number as it is shown: "XX123" is "XX 123".
    static func display(_ number: String) -> String {
        let text = tidy(number)
        if let (letters, rest) = WatchMatch.lettersAndNumber(text) { return letters + " " + rest }
        if let (code, rest) = codeAndRest(text), WatchMatch.scalars(rest).first.map(WatchMatch.isDigit) == true { return code + " " + rest }
        return text
    }

    /// Whether a callsign is a scheduled airline's: three letters that are
    /// in `airlines`, then a number. Only such a flight is ever asked about
    /// on the network, by route or by area (the #150 review, F5); any other
    /// is found only in what the map already shows.
    static func isScheduledAirline(callsign: String?, airlines: Set<String>) -> Bool {
        guard let callsign, let (letters, number) = WatchMatch.lettersAndNumber(WatchMatch.normalCallsign(callsign))
        else { return false }
        return WatchMatch.isNumberShape(number) && airlines.contains(letters)
    }
}

/// Which of the app's airlines a typed flight number may name: the
/// scheduled passenger airlines. The two fractional operators (whose
/// two-letter fields belong to other carriers) and the four cargo airlines
/// of the app's badge table are left out.
enum WatchAirlines {
    static let leftOut: Set<String> = ["EJA", "LXJ", "FDX", "UPS", "GTI", "ABX"]

    /// The three-letter codes kept, from the badge table's.
    static func scheduled(_ icaoCodes: [String]) -> Set<String> {
        Set(icaoCodes).subtracting(leftOut)
    }

    /// Two-character code to the three-letter codes that use it, from the
    /// badge table's (three-letter, two-character) pairs; those left out
    /// are not in it.
    static func iataToIcao(_ pairs: [(icao: String, iata: String)]) -> [String: [String]] {
        var map: [String: [String]] = [:]
        for p in pairs.sorted(by: { $0.icao < $1.icao }) where !leftOut.contains(p.icao) && !p.iata.isEmpty {
            map[p.iata, default: []].append(p.icao)
        }
        return map
    }
}

// ---- what the map draws for a watch (#161) --------------------------------------

struct WatchMark: Identifiable, Equatable {
    /// The watch's id.
    let id: UUID
    var kind: Watch.Target.Kind
    var hex: String?
    /// The flight number as typed, spaced; else the tail; else the address.
    var name: String
    /// The callsign, for the map's tag.
    var tag: String
    var state: Watch.State
    /// [lat, lon]: heard, or the estimate.
    var position: [Double]?
    var track: Double?
    /// The position is worked out, not heard.
    var estimated: Bool
    var trail: [WatchTrail.Point]
    var destination: [Double]?
    /// Whether the dashed path to the destination is drawn.
    var pathShown: Bool
    var leftNm: Double?
    var etaS: Int?
    /// A scheduled airline's flight, which the network may be asked about
    /// (the #150 review, F5). Only such a flight is followed through gaps:
    /// any other is followed as any aircraft, while it is on the map.
    var scheduled: Bool
    /// Drawn as an airliner on the map; an estimate is the plain arrow.
    var airliner: Bool { scheduled && !estimated }

    init(id: UUID, kind: Watch.Target.Kind, hex: String? = nil, name: String, tag: String,
         state: Watch.State, position: [Double]? = nil, track: Double? = nil, estimated: Bool = false,
         trail: [WatchTrail.Point] = [], destination: [Double]? = nil, pathShown: Bool = false,
         leftNm: Double? = nil, etaS: Int? = nil, scheduled: Bool = false) {
        self.id = id; self.kind = kind; self.hex = hex; self.name = name; self.tag = tag
        self.state = state; self.position = position; self.track = track; self.estimated = estimated
        self.trail = trail; self.destination = destination; self.pathShown = pathShown
        self.leftNm = leftNm; self.etaS = etaS; self.scheduled = scheduled
    }
}
