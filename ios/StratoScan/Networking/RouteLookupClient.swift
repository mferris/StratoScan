import Foundation

/// An aircraft's route ready to show (#77, #118). `cities` is for the map's
/// full tags: "Atlanta → Raleigh/Durham". `compact` is each stop's code,
/// "ATL → RDU". `detail` is for the details:
/// "Atlanta (ATL) → Raleigh/Durham (RDU)". Both end "(unconfirmed)" when the
/// route doesn't fit where the aircraft is. A route from a radar older than
/// #118 has only its cities, and both show those.
struct RouteText {
    let cities: String
    let compact: String
    let detail: String
    /// Each stop as `detail` words it, for the details' From and To; empty
    /// for a route with only its cities.
    let ends: [String]
    let plausible: Bool
}

extension FeedRoute {
    /// "ATL → RDU": the feed's own codes, else each stop's code ("?" for a
    /// stop without one), else the cities when there are no stops at all.
    var compactText: String {
        if let codes, !codes.isEmpty { return codes }
        if let stops, stops.count >= 2 { return stops.map { $0.code ?? "?" }.joined(separator: " → ") }
        return text
    }

    /// "Atlanta → Raleigh/Durham": a stop without a city shows its code.
    var citiesText: String {
        guard let stops, stops.count >= 2 else { return text }
        return stops.map { $0.city ?? $0.code ?? "?" }.joined(separator: " → ")
    }

    /// "Atlanta (ATL) → Raleigh/Durham (RDU)": a stop without a city shows its
    /// code alone, one without a code its city alone.
    var detailText: String {
        stopTexts.isEmpty ? text : stopTexts.joined(separator: " → ")
    }

    var stopTexts: [String] {
        guard let stops, stops.count >= 2 else { return [] }
        return stops.map { s in
            switch (s.city, s.code) {
            case let (city?, code?): return "\(city) (\(code))"
            case let (city?, nil): return city
            case let (nil, code?): return code
            case (nil, nil): return "?"
            }
        }
    }
}

/// Looks up the routes of aircraft the radar didn't send one for (a radar
/// from before the core feed, or the network's aircraft beyond the ring), from
/// the StratoScan relay's POST /v1/routes (#118). The relay answers from
/// Virtual Radar Server's standing data (CC0), which only the relay fetches,
/// from GitHub: neither the phone nor a radar ever asks GitHub itself. The
/// phone sends callsigns only, never a position, signed with its relay key,
/// so a phone with no radar paired gets routes too.
///
/// Up to 100 callsigns go in one POST, at most one POST every 5 s. Results,
/// including "no route", are kept for the session. A callsign the relay
/// left out of its answer (it couldn't fetch that airline's file this time)
/// is asked again a little later; a failure is never kept as "no route". A
/// refusal (403/429) or any other failure holds every lookup back for a
/// while, longer after a refusal, and as long as Retry-After asks.
///
/// Whether the route fits where the aircraft is ("plausible") is worked out
/// here, as the radar does (deploy/core-feed.py), since the relay never
/// gets a position: see `RoutePlausibility`.
///
/// @MainActor (not a separate actor) so RadarView's Canvas draw loop —
/// which runs on the main thread every frame — can read `cache` directly
/// without an async hop, matching how the web version reads routeCache
/// synchronously inside its own per-frame draw loop.
@MainActor
final class RouteLookupClient {
    /// The least time between two POSTs from this phone.
    private let batchInterval: TimeInterval = 5
    /// The relay takes at most 100 callsigns in one POST.
    private let batchMax = 100
    /// How long a callsign the relay left out waits before it is asked again.
    private let omittedRetry: TimeInterval = 15
    /// Callsigns waiting during a long hold pile up; past this the oldest go
    /// (most have left the sky by then, and are asked again if seen again),
    /// as core-feed.py's ROUTE_QUEUE_MAX does.
    private let queueMax = 500
    /// Answers kept for the session; past this they are all dropped and
    /// asked again as aircraft are seen, so a long wall-mode run stays small.
    private let cacheMax = 5000

    private(set) var cache: [String: FeedRoute?] = [:]

    /// An aircraft's route: the radar's, else this lookup's. One asked with
    /// no position (a watched flight's, #162) has not been judged yet: it
    /// is judged here, against this aircraft's position.
    func answer(for p: PlaneState) -> FeedRoute? {
        p.feedRoute ?? (cache[p.cs] ?? nil).map { Self.now($0, for: p) }
    }

    /// This lookup's route as it stands for an aircraft now: cut to the leg
    /// being flown where that is clear, as the radar does with its own.
    private static func now(_ r: FeedRoute, for p: PlaneState) -> FeedRoute {
        guard let stops = r.stops, let lat = p.lat, let lon = p.lon else { return r }
        let points = stops.map { s in s.lat.flatMap { la in s.lon.map { (la, $0) } } }
        let (fits, leg) = RoutePlausibility.leg(lat: lat, lon: lon, track: p.realHdg, vrate: p.vrate, stops: points)
        guard let leg, stops.count > 2 else { return FeedRoute(text: r.text, plausible: fits, codes: r.codes, stops: stops) }
        let flown = Array(stops[leg...(leg + 1)])
        return FeedRoute(text: flown.map { $0.city ?? $0.code ?? "?" }.joined(separator: " → "), plausible: true,
                         codes: flown.map { $0.code ?? "?" }.joined(separator: " → "), stops: flown)
    }

    /// The route to show for an aircraft: the radar's, else this lookup's.
    func route(for p: PlaneState) -> RouteText? {
        guard let r = answer(for: p) else { return nil }
        let plausible = r.plausible != false
        let mark = plausible ? "" : " (unconfirmed)"
        return RouteText(cities: r.citiesText + mark, compact: r.compactText + mark, detail: r.detailText + mark,
                         ends: r.stopTexts, plausible: plausible)
    }

    /// True once a lookup for this aircraft finished with no route (the
    /// details then say "Route unknown"); false while it is pending, never
    /// asked, or when the radar sent a route.
    func routeUnknown(for p: PlaneState) -> Bool {
        guard p.feedRoute == nil, case .some(.none) = cache[p.cs] else { return false }
        return true
    }

    private var pending: Set<String> = []
    private var queue: [(callsign: String, lat: Double?, lon: Double?)] = []
    /// The callsigns in `queue`, for a quick "already asked?".
    private var queued: Set<String> = []
    /// Callsigns the relay left out, and when they may be asked again.
    private var retryAt: [String: Date] = [:]
    private var flushTask: Task<Void, Never>?
    /// When the last POST went, and when the next may go after a failure.
    private var lastPost: Date = .distantPast
    private var holdUntil: Date = .distantPast
    /// How long the current failure streak holds lookups back; reset by a 200.
    private var backoff: TimeInterval = 0

    /// Asks for a callsign's route. The position (nil when unknown) stays on
    /// the phone: it only decides whether the answer is plausible.
    func queueLookup(callsign: String, lat: Double?, lon: Double?) {
        guard cache[callsign] == nil, !pending.contains(callsign) else { return }
        if let at = retryAt[callsign], at > Date() { return }
        guard !queued.contains(callsign) else { return }
        queue.append((callsign, lat, lon))
        queued.insert(callsign)
        if queue.count > queueMax {
            for e in queue.prefix(queue.count - queueMax) { queued.remove(e.callsign) }
            queue.removeFirst(queue.count - queueMax)
        }
        scheduleFlush()
    }

    /// Forget that a callsign had no route, so it can be asked again (#162):
    /// a flight being watched may be given one later. Only a "no route"
    /// answer and its wait are dropped; a route that was found is kept, and
    /// a question already on its way is left alone.
    func forget(callsign: String) {
        if case .some(.none) = cache[callsign] { cache[callsign] = nil }
        retryAt[callsign] = nil
    }

    /// One flush at a time: half a second from now (so one feed poll's
    /// callsigns go together), 5 s after the last POST, or the end of a hold.
    private func scheduleFlush() {
        guard flushTask == nil, !queue.isEmpty else { return }
        let at = max(Date().addingTimeInterval(0.5), lastPost.addingTimeInterval(batchInterval), holdUntil)
        let wait = max(0, at.timeIntervalSinceNow)
        flushTask = Task { [weak self] in
            try? await Task.sleep(nanoseconds: UInt64(wait * 1_000_000_000))
            await self?.flush()
        }
    }

    private func flush() async {
        flushTask = nil
        guard !queue.isEmpty else { return }
        // A flush scheduled while the last POST was still out was timed
        // before that POST failed: the hold it set wins.
        if Date() < holdUntil || Date() < lastPost.addingTimeInterval(batchInterval) {
            scheduleFlush()
            return
        }
        let batch = Array(queue.prefix(batchMax))
        queue.removeFirst(batch.count)
        for e in batch { queued.remove(e.callsign); pending.insert(e.callsign) }
        let now = Date()
        retryAt = retryAt.filter { $0.value > now }
        if cache.count > cacheMax { cache.removeAll(keepingCapacity: true) }

        struct Stop: Decodable {
            let icao: String?; let iata: String?; let name: String?; let city: String?
            let lat: Double?; let lon: Double?
        }
        struct Answer: Decodable { let stops: [Stop]? }
        struct Reply: Decodable { let routes: [String: Answer?] }

        lastPost = Date()
        let (status, data, retryAfter) = await RelayClient().routes(batch.map(\.callsign))
        if status == 200, let reply = try? JSONDecoder().decode(Reply.self, from: data) {
            backoff = 0
            for e in batch {
                // Keyed by the callsign as asked; the relay's own spelling
                // ("AAL123" for "AAL0123") is accepted too.
                guard let answer = reply.routes[e.callsign] ?? RouteCallsign.normalized(e.callsign).flatMap({ reply.routes[$0] }) else {
                    // Left out: the relay couldn't fetch its files this time.
                    retryAt[e.callsign] = Date().addingTimeInterval(omittedRetry)
                    continue
                }
                retryAt[e.callsign] = nil
                // As the core feed words it (core-feed.py): every stop, and an
                // implausible route kept but marked, as the kiosk shows it.
                let raw = answer?.stops ?? []
                let stops = raw.map { a in
                    FeedRouteStop(code: [a.iata, a.icao].compactMap { $0 }.first { !$0.isEmpty },
                                  city: a.city.flatMap { $0.isEmpty ? nil : $0 },
                                  name: a.name, lat: a.lat, lon: a.lon)
                }
                if stops.count >= 2 {
                    // Asked with no position: not judged yet, so an aircraft
                    // seen later is judged by its own (answer(for:)).
                    let plausible: Bool? = e.lat == nil || e.lon == nil ? nil : RoutePlausibility.plausible(
                        lat: e.lat, lon: e.lon,
                        stops: raw.map { s in s.lat.flatMap { la in s.lon.map { (la, $0) } } })
                    cache[e.callsign] = FeedRoute(text: stops.map { $0.city ?? $0.code ?? "?" }.joined(separator: " → "),
                                                  plausible: plausible,
                                                  codes: stops.map { $0.code ?? "?" }.joined(separator: " → "),
                                                  stops: stops)
                } else {
                    cache[e.callsign] = FeedRoute?.none
                }
            }
        } else {
            // A refusal, a server error or a network hiccup: nothing is
            // cached, so these callsigns are asked again when next seen.
            hold(after: status, retryAfter: retryAfter)
        }

        for e in batch { pending.remove(e.callsign) }
        scheduleFlush()
    }

    /// Hold every lookup back after a failure: 10 minutes after a refusal
    /// (403, 429), doubling to 2 hours; 1 minute after anything else,
    /// doubling to 30 minutes; and never less than Retry-After asks.
    private func hold(after status: Int, retryAfter: String?) {
        let refused = status == 403 || status == 429
        let first: TimeInterval = refused ? 600 : 60
        let cap: TimeInterval = refused ? 7200 : 1800
        backoff = min(cap, max(first, backoff * 2))
        var wait = backoff
        if let s = retryAfter?.trimmingCharacters(in: .whitespaces), let secs = TimeInterval(s), secs > 0 {
            wait = max(wait, min(secs, 86_400))
        }
        holdUntil = Date().addingTimeInterval(wait)
    }
}

/// A callsign as VRS standing data files it (routes/schema-01/README.md):
/// a three-letter ICAO airline code, then the flight number without its
/// leading zeros, so ADS-B's "AAL0123" is "AAL123". IATA two-letter codes
/// are not mapped to ICAO ones: ADS-B callsigns use the ICAO code. Nil for a
/// callsign that isn't an airline flight (a registration such as N123AB).
enum RouteCallsign {
    static func normalized(_ callsign: String) -> String? {
        let cs = callsign.trimmingCharacters(in: .whitespaces).uppercased()
        let chars = Array(cs)
        guard chars.count > 3, chars.prefix(3).allSatisfy({ $0.isASCII && $0.isLetter }),
              let first = chars.dropFirst(3).first, first.isASCII, first.isNumber else { return nil }
        var number = String(String(chars.dropFirst(3)).drop { $0 == "0" })
        if number.first?.isNumber != true { number = "0" + number }
        // n, nn, nA, nnn, nnA, nAA, nnnn, nnnA, nnAA
        guard number.range(of: #"^([0-9]{1,4}|[0-9]{1,3}[A-Z]|[0-9]{1,2}[A-Z]{2})$"#, options: .regularExpression) != nil
        else { return nil }
        return String(chars.prefix(3)) + number
    }
}

/// Whether a route fits where the aircraft is, the rule the radar uses too
/// (deploy/core-feed.py), worked out on the phone because the relay never
/// gets a position: plausible when, for at least one leg between two stops
/// with known coordinates, the aircraft is within max(100 nm, 20% of that
/// leg's length) of the great-circle segment between them (the distance to
/// the nearer end when it is beyond either end). A route with no such leg,
/// or an aircraft with no position, counts as plausible. Worked out once,
/// with the position the callsign was asked with; an answer asked with none
/// is worked out when an aircraft with a position shows it.
enum RoutePlausibility {
    static let earthNm = 3440.065

    static func plausible(lat: Double?, lon: Double?, stops: [(Double, Double)?]) -> Bool {
        guard let lat, let lon, stops.count >= 2 else { return true }
        var judged = false
        for i in 0..<(stops.count - 1) {
            guard let a = stops[i], let b = stops[i + 1] else { continue }
            judged = true
            let leg = distanceNm(a, b)
            if segmentDistanceNm(from: (lat, lon), a, b) <= max(100, 0.2 * leg) { return true }
        }
        return !judged
    }

    /// Whether the route fits the aircraft, and which leg it is flying,
    /// nothing when that is not clear: route_leg in deploy/core-feed.py, and
    /// tests/fixtures/route-legs.json holds both to it.
    static func leg(lat: Double, lon: Double, track: Double?, vrate: Double?, stops: [(Double, Double)?]) -> (fits: Bool, leg: Int?) {
        let here = (lat, lon)
        var known = false
        var legs: [(i: Int, off: Double?)] = []
        for i in 0..<max(0, stops.count - 1) {
            guard let a = stops[i], let b = stops[i + 1] else { continue }
            known = true
            guard segmentDistanceNm(from: here, a, b) <= max(100, 0.2 * distanceNm(a, b)) else { continue }
            let off = track.map { t -> Double in
                let d = abs(t - bearing(here, b) * 180 / .pi).truncatingRemainder(dividingBy: 360)
                return min(d, 360 - d)
            }
            if let off, off > 100, min(distanceNm(here, a), distanceNm(here, b)) > 100 { continue }
            legs.append((i, off))
        }
        guard known else { return (true, nil) }
        guard !legs.isEmpty else { return (false, nil) }
        guard stops.allSatisfy({ $0 != nil }) else { return (true, nil) }
        if legs.count == 1 { return (true, legs[0].i) }
        // by a stop it turns every way: only a climb out of it, or a descent
        // into it, says which leg
        func by(_ i: Int) -> Bool { stops[i].map { distanceNm(here, $0) <= 60 } ?? false }
        if legs.contains(where: { by($0.i) || by($0.i + 1) }) {
            guard let vrate, abs(vrate) >= 300 else { return (true, nil) }
            let on = legs.filter { by(vrate > 0 ? $0.i : $0.i + 1) }
            return (true, on.count == 1 ? on[0].i : nil)
        }
        if track != nil {
            let best = legs.sorted { ($0.off ?? 180) < ($1.off ?? 180) }
            if let a = best[0].off, let b = best[1].off, a <= 60, b - a >= 30 { return (true, best[0].i) }
        }
        return (true, nil)
    }

    static func distanceNm(_ p: (Double, Double), _ q: (Double, Double)) -> Double {
        angle(p, q) * earthNm
    }

    /// The distance from `p` to the great-circle segment from `a` to `b`.
    static func segmentDistanceNm(from p: (Double, Double), _ a: (Double, Double), _ b: (Double, Double)) -> Double {
        let d13 = angle(a, p), d12 = angle(a, b)
        guard d12 > 1e-9 else { return d13 * earthNm }
        let dTheta = bearing(a, p) - bearing(a, b)
        // Behind the start: the start is nearest.
        if cos(dTheta) < 0 { return d13 * earthNm }
        let xt = asin(max(-1, min(1, sin(d13) * sin(dTheta))))
        let at = acos(max(-1, min(1, cos(d13) / max(1e-12, cos(xt)))))
        // Past the end: the end is nearest.
        if at > d12 { return angle(b, p) * earthNm }
        return abs(xt) * earthNm
    }

    private static func rad(_ d: Double) -> Double { d * .pi / 180 }

    /// The central angle between two points (haversine), in radians.
    private static func angle(_ p: (Double, Double), _ q: (Double, Double)) -> Double {
        let dLat = rad(q.0 - p.0), dLon = rad(q.1 - p.1)
        let h = sin(dLat / 2) * sin(dLat / 2) + cos(rad(p.0)) * cos(rad(q.0)) * sin(dLon / 2) * sin(dLon / 2)
        return 2 * atan2(sqrt(h), sqrt(max(0, 1 - h)))
    }

    private static func bearing(_ p: (Double, Double), _ q: (Double, Double)) -> Double {
        let y = sin(rad(q.1 - p.1)) * cos(rad(q.0))
        let x = cos(rad(p.0)) * sin(rad(q.0)) - sin(rad(p.0)) * cos(rad(q.0)) * cos(rad(q.1 - p.1))
        return atan2(y, x)
    }
}
