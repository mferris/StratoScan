import Foundation

/// What a flight's Lock Screen card (#172) should say now, and whether that
/// is worth an update. No ActivityKit here, so it can be tested on a Mac.
/// Times are fixed ones, never "so long from now": the app may have slept
/// since the flight was last heard.
enum FlightCard {
    /// A landing time this much different is a change; less is the estimate breathing.
    static let etaStepS = 60.0
    /// Otherwise the card is freshened this often.
    static let freshenS = 300.0
    /// With no landing time ahead, the card is old this long after it was written.
    static let staleS = 1_800.0
    /// How long a landed flight's card stays.
    static let landedKeepS = 900.0
    /// How long one on the ground somewhere else stays, once no longer heard.
    static let groundKeepS = 3_600.0

    struct Say: Equatable {
        enum Phase: String { case flying, approach, lost, ground, landed, ended }
        var phase: Phase
        var name = ""
        var origin: String?
        var destination: String?
        var eta: Double?
        var start: Double?
        var estimated = false
        var at: Double
        var said: Double
        /// Nothing more will come: the card can be ended. A flight that
        /// probably landed, or is down somewhere else, can still go on.
        var over = false
    }

    /// Whether a card can be started: only in the air. Before that nothing
    /// would tell the card, with the app closed, that the flight had left.
    static func offered(_ w: Watch) -> Bool {
        guard w.target.kind == .flight, let m = w.matched, m.hex != nil, m.over != true, m.elsewhere != true else { return false }
        switch m.state {
        case .airborne, .estimated, .approach: return true
        default: return false
        }
    }

    /// Nothing means the flight's card goes at once: it left the list.
    /// `left` is the time to go the app shows, from where it was last heard.
    static func say(_ w: Watch?, name: String, left: Int?, now: Int) -> Say? {
        guard let w, w.target.kind == .flight else { return nil }
        let now = Double(now)
        guard let m = w.matched, m.hex != nil else { return Say(phase: .ended, name: name, at: now, said: now, over: true) }
        let heard = Double(m.last?.at ?? Int(now))
        var s = Say(phase: .flying, name: name, at: heard, said: now)
        if m.routeUnconfirmed != true { s.origin = m.origin; s.destination = m.destination }
        if m.over == true || m.state == .landed || m.state == .probablyLanded {
            s.phase = .landed
            s.at = (m.landedAt ?? m.fired?.last { $0.moment == .landed }?.at).map(Double.init) ?? heard
            s.estimated = m.over == true || m.state != .landed
            s.over = m.over == true || m.state == .landed || now - s.at >= landedKeepS
            return s
        }
        if m.elsewhere == true {
            s.phase = .ground
            s.over = now - heard >= groundKeepS
            return s
        }
        switch m.state {
        case .airborne, .estimated: break
        case .approach: s.phase = .approach
        case .lost: s.phase = .lost; s.estimated = true; return s
        default: s.phase = .ended; s.over = true; return s
        }
        s.estimated = m.state == .estimated
        guard let left, let last = m.last else { return s }
        s.eta = heard + Double(left)
        if let o = m.originPos, o.count == 2, let d = m.destinationPos, d.count == 2, m.routeUnconfirmed != true {
            let toGo = WatchMatch.distanceNm([last.lat, last.lon], d)
            if toGo > 0 { s.start = heard - Double(left) * WatchMatch.distanceNm(o, [last.lat, last.lon]) / toGo }
        }
        return s
    }

    static func changed(_ old: Say, _ new: Say) -> Bool {
        if old.phase != new.phase || old.estimated != new.estimated || old.name != new.name || old.origin != new.origin
            || old.destination != new.destination || (old.eta == nil) != (new.eta == nil) { return true }
        if let a = old.eta, let b = new.eta, abs(a - b) >= etaStepS { return true }
        return new.said - old.said >= freshenS
    }

    /// When the card is old if the app writes nothing more.
    static func stale(_ s: Say) -> Double {
        if let eta = s.eta, eta > s.said { return eta }
        return s.said + staleS
    }
}
