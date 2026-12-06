import Foundation

/// An aircraft's route ready to show (#77, #118). `compact` is for the map's
/// tags: each stop's code, "ATL → RDU". `detail` is for the details:
/// "Atlanta (ATL) → Raleigh/Durham (RDU)". Both end "(unconfirmed)" when the
/// route doesn't fit where the aircraft is. A route from a radar older than
/// #118 has only its cities, and both show those.
struct RouteText {
    let compact: String
    let detail: String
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

    /// "Atlanta (ATL) → Raleigh/Durham (RDU)": a stop without a city shows its
    /// code alone, one without a code its city alone.
    var detailText: String {
        guard let stops, stops.count >= 2 else { return text }
        return stops.map { s in
            switch (s.city, s.code) {
            case let (city?, code?): return "\(city) (\(code))"
            case let (city?, nil): return city
            case let (nil, code?): return code
            case (nil, nil): return "?"
            }
        }.joined(separator: " → ")
    }
}

/// Looks up the routes of aircraft the radar didn't send one for (a radar
/// from before the core feed, or adsb.lol's aircraft beyond the ring),
/// from adsb.im's route API, on adsb.im's terms (#118): since late 2026 it
/// answers 403 to a client that doesn't
///   - name itself in its User-Agent with a way to reach its maintainer
///     (the project's public issues page, never a person's details),
///   - use plain http (http://adsb.im, not https),
///   - batch: callsigns gathered for at least 30 s before each POST, so
///     at most one POST every 30 s from each phone.
/// The relay no longer asks for routes: a Worker can't hold callsigns from
/// every radar for 30 s, so each radar and phone asks adsb.im itself.
///
/// Results, including "no route", are kept for the session; a failure is
/// never kept as "no route", so those callsigns are asked again later. A
/// refusal (403/429) or a server error holds every lookup back for a while,
/// longer after a refusal, and as long as Retry-After asks.
///
/// @MainActor (not a separate actor) so RadarView's Canvas draw loop —
/// which runs on the main thread every frame — can read `cache` directly
/// without an async hop, matching how the web version reads routeCache
/// synchronously inside its own per-frame draw loop.
@MainActor
final class RouteLookupClient {
    private let routeAPIURL = URL(string: "http://adsb.im/api/0/routeset")!
    private let userAgent: String = {
        let v = Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "1"
        return "StratoScan-iOS/\(v) (+https://github.com/mferris/StratoScan/issues)"
    }()
    /// adsb.im's minimum between two POSTs from one client.
    private let batchInterval: TimeInterval = 30
    private let batchMax = 50

    private(set) var cache: [String: FeedRoute?] = [:]

    /// The route to show for an aircraft: the radar's, else this lookup's.
    func route(for p: PlaneState) -> RouteText? {
        guard let r = p.feedRoute ?? (cache[p.cs] ?? nil) else { return nil }
        let plausible = r.plausible != false
        let mark = plausible ? "" : " (unconfirmed)"
        return RouteText(compact: r.compactText + mark, detail: r.detailText + mark, plausible: plausible)
    }
    private var pending: Set<String> = []
    private var queue: [(callsign: String, lat: Double, lon: Double)] = []
    private var flushTask: Task<Void, Never>?
    /// When the last POST went, and when the next may go after a failure.
    private var lastPost: Date = .distantPast
    private var holdUntil: Date = .distantPast
    /// How long the current failure streak holds lookups back; reset by a 200.
    private var backoff: TimeInterval = 0

    func queueLookup(callsign: String, lat: Double, lon: Double) {
        guard cache[callsign] == nil, !pending.contains(callsign) else { return }
        guard !queue.contains(where: { $0.callsign == callsign }) else { return }
        queue.append((callsign, lat, lon))
        scheduleFlush()
    }

    /// One flush at a time, no sooner than 30 s from now (the batch gathers
    /// callsigns that long), 30 s after the last POST, or the end of a hold.
    private func scheduleFlush() {
        guard flushTask == nil, !queue.isEmpty else { return }
        let at = max(Date().addingTimeInterval(batchInterval), lastPost.addingTimeInterval(batchInterval), holdUntil)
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
        // before that POST failed: the hold it set wins, or a refused phone
        // would go on asking every 30 s.
        if Date() < holdUntil || Date() < lastPost.addingTimeInterval(batchInterval) {
            scheduleFlush()
            return
        }
        let batch = Array(queue.prefix(batchMax))
        queue.removeFirst(batch.count)
        for e in batch { pending.insert(e.callsign) }

        struct PlaneQuery: Encodable { let callsign: String; let lat: Double; let lng: Double }
        struct RequestBody: Encodable { let planes: [PlaneQuery] }
        struct Airport: Decodable { let iata: String?; let icao: String?; let location: String?; let name: String? }
        struct RouteResponse: Decodable {
            let callsign: String?
            let plausible: Bool?
            let _airports: [Airport]?
        }

        lastPost = Date()
        do {
            var req = URLRequest(url: routeAPIURL)
            req.httpMethod = "POST"
            req.timeoutInterval = 10      // not iOS's 60 s: the batch's callsigns wait on it (#86)
            req.setValue("application/json", forHTTPHeaderField: "Content-Type")
            req.setValue(userAgent, forHTTPHeaderField: "User-Agent")
            req.httpBody = try JSONEncoder().encode(RequestBody(planes: batch.map { PlaneQuery(callsign: $0.callsign, lat: $0.lat, lng: $0.lon) }))
            let (data, response) = try await URLSession.bounded.data(for: req)
            let status = (response as? HTTPURLResponse)?.statusCode ?? 0
            guard status == 200 else {
                hold(after: status, retryAfter: (response as? HTTPURLResponse)?.value(forHTTPHeaderField: "Retry-After"))
                throw URLError(.badServerResponse)
            }
            backoff = 0
            let routes = try JSONDecoder().decode([RouteResponse].self, from: data)

            var found: Set<String> = []
            for r in routes {
                guard let cs = r.callsign else { continue }
                found.insert(cs)
                // As the core feed words it (core-feed.py): every stop, and an
                // implausible route kept but marked, as the kiosk shows it.
                let stops = (r._airports ?? []).map { a in
                    FeedRouteStop(code: [a.iata, a.icao].compactMap { $0 }.first { !$0.isEmpty },
                                  city: a.location.flatMap { $0.isEmpty ? nil : $0 },
                                  name: a.name)
                }
                if stops.count >= 2 {
                    cache[cs] = FeedRoute(text: stops.map { $0.city ?? $0.code ?? "?" }.joined(separator: " → "),
                                          plausible: r.plausible != false,
                                          codes: stops.map { $0.code ?? "?" }.joined(separator: " → "),
                                          stops: stops)
                } else {
                    cache[cs] = FeedRoute?.none
                }
            }
            for e in batch where !found.contains(e.callsign) {
                cache[e.callsign] = FeedRoute?.none
            }
        } catch {
            // A refusal, a server error or a network hiccup: nothing is
            // cached, so these callsigns are asked again when next seen.
            if holdUntil < Date() { hold(after: 0, retryAfter: nil) }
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
