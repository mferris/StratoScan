import Foundation

/// The StratoScan relay (relay/ in this repository): pairing now, notifications
/// from roadmap 2.1.
struct RelayClient {
    /// The relay this copy was built for: STRATOSCAN_RELAY_HOST in
    /// Config/Team.xcconfig, which git ignores, by way of the Info.plist. Nil
    /// when none is set, as in a plain build of this repository: the radar at
    /// home works, and everything that needs a relay is off.
    #if DEBUG
    /// A development build can be pointed at a local relay (`wrangler dev`)
    /// from the simulator: `SIMCTL_CHILD_STRATOSCAN_RELAY=http://127.0.0.1:8787`.
    static let baseURL = ProcessInfo.processInfo.environment["STRATOSCAN_RELAY"].flatMap(URL.init(string:)) ?? built
    #else
    static let baseURL = built
    #endif
    private static let built = address(host: Bundle.main.object(forInfoDictionaryKey: "StratoScanRelayHost") as? String)
    static var isSet: Bool { baseURL != nil }
    /// Said where a relay is needed and there is none.
    static let missing = "This copy of StratoScan has no relay set, so there are no alerts or network aircraft."

    /// https on a bare host name, with a port or not; nil for anything else.
    static func address(host: String?) -> URL? {
        guard let host = host?.trimmingCharacters(in: .whitespaces),
              host.range(of: #"^[A-Za-z0-9]([A-Za-z0-9.-]*[A-Za-z0-9])?(:[0-9]{1,5})?$"#, options: .regularExpression) != nil
        else { return nil }
        return URL(string: "https://" + host)
    }

    struct Failure: LocalizedError {
        let message: String
        /// The relay's HTTP status; 0 when it never answered.
        var status = 0
        /// The relay's own word for why, where it gives one ("not_allowed").
        var reason: String? = nil
        var errorDescription: String? { message }
    }

    struct PairedUnit: Decodable {
        let unit: String
        let created: Int
    }

    func pair(unit: String, secret: String, name: String) async throws {
        _ = try await send("POST", "/v1/pair", ["unit": unit, "secret": secret, "name": name])
    }

    func units() async throws -> [PairedUnit] {
        struct Reply: Decodable { let units: [PairedUnit] }
        let data = try await send("GET", "/v1/phone/units", nil)
        return try JSONDecoder().decode(Reply.self, from: data).units
    }

    func unpair(unit: String) async throws {
        _ = try await send("POST", "/v1/phone/unpair", ["unit": unit])
    }

    func register(token: String, environment: String, kinds: [String], liveActivityToken: String?, name: String? = nil) async throws {
        var body: [String: Any] = ["token": token, "env": environment, "kinds": kinds]
        // what its radars call this phone: see PhoneName
        if let name { body["name"] = name }
        if let la = liveActivityToken { body["la_start_token"] = la }
        _ = try await send("POST", "/v1/phone/register", body)
    }

    /// What this phone's radars call it, for a phone that hasn't registered
    /// for alerts (no notifications, so no token to register with).
    func setName(_ name: String) async throws {
        _ = try await send("POST", "/v1/phone/name", ["name": name])
    }

    /// Which alerts this phone wants, for a phone with no push token to
    /// register with (notifications off in iOS). An empty list means "send
    /// this phone nothing". Answers whether the relay holds a token for it.
    func setKinds(_ kinds: [String]) async throws -> Bool {
        struct Reply: Decodable { let registered: Bool? }
        let data = try await send("POST", "/v1/phone/kinds", ["kinds": kinds])
        return (try? JSONDecoder().decode(Reply.self, from: data))?.registered ?? false
    }

    /// The update token of a Live Activity the relay just started, so it can end it.
    func reportActivity(unit: String, hex: String, token: String) async throws {
        _ = try await send("POST", "/v1/phone/activity", ["unit": unit, "hex": hex, "token": token])
    }

    /// A paired radar's box key and its signature (roadmap 2.7); the caller
    /// checks the signature against the radar's id (LocationBox).
    func boxKey(unit: String) async throws -> (key: String, sig: String) {
        struct Reply: Decodable { let key: String; let sig: String }
        let r = try JSONDecoder().decode(Reply.self, from: try await send("POST", "/v1/phone/boxkey", ["unit": unit]))
        return (r.key, r.sig)
    }

    /// This phone's location for one radar, sealed (LocationBox); nil withdraws it.
    func location(unit: String, blob: String?) async throws {
        let value: Any = blob ?? NSNull()      // JSON null withdraws it
        _ = try await send("POST", "/v1/phone/location", ["unit": unit, "blob": value])
    }

    /// This phone's watch list for one radar, sealed (WatchAlertBox); with
    /// no list, the one the relay holds is deleted (#159). Answers the
    /// list's number at the relay.
    @discardableResult
    func watches(unit: String?, blob: String?) async throws -> Int? {
        struct Reply: Decodable { let rev: Int? }
        var body: [String: Any] = ["blob": blob ?? NSNull()]
        if let unit { body["unit"] = unit }
        let data = try await send("POST", "/v1/phone/watches", body)
        return (try? JSONDecoder().decode(Reply.self, from: data))?.rev
    }

    /// Whether this phone may have watch alerts, what the relay holds of its
    /// list, and the sealed alerts not collected yet. `ack`: the alerts this
    /// phone has opened, which the relay then deletes. `shown`: the last
    /// version this phone read of the flights added at the radar's screen; a
    /// newer one comes with the answer.
    func watchStatus(unit: String, ack: [String], shown: Int? = nil) async throws -> WatchListReporter.Held {
        struct Reply: Decodable {
            struct Shown: Decodable { let rev: Int; let blob: String }
            struct Missed: Decodable { let key: String; let at: Int; let blob: String }
            let allowed: Bool?
            let have: Bool?
            let unit: String?
            let rev: Int?
            let collected: Int?
            let missed: [Missed]?
            let shown: Shown?
        }
        var body: [String: Any] = ["unit": unit]
        if !ack.isEmpty { body["ack"] = ack }
        if let shown { body["shown"] = shown }
        let r = try JSONDecoder().decode(Reply.self, from: try await send("POST", "/v1/phone/watches/status", body))
        return .init(status: 200, allowed: r.allowed ?? false, have: r.have ?? false, unit: r.unit, rev: r.rev, collected: r.collected,
                     missed: (r.missed ?? []).map { .init(key: $0.key, at: $0.at, blob: $0.blob) },
                     shown: r.shown.map { .init(rev: $0.rev, blob: $0.blob) })
    }

    func testPush() async throws {
        _ = try await send("POST", "/v1/phone/test", [:])
    }

    /// The network's aircraft within `nm` of `at`, which is already rounded
    /// to 0.5 degrees (the relay refuses anything finer), no older than
    /// `maxAge` seconds (2026-12-11, #127, #128). Any signed phone may ask,
    /// paired with a radar or not. The signature covers the path, not the
    /// query. The status is 0 when the relay never answered.
    func aircraft(around at: Coordinate, nm: Int, maxAge: Int) async -> (status: Int, data: Data, retryAfter: String?) {
        let path = "/v1/net/aircraft"
        guard var parts = Self.baseURL.flatMap({ URLComponents(url: $0, resolvingAgainstBaseURL: false) }) else { return (0, Data(), nil) }
        parts.path = path
        parts.percentEncodedQuery = String(format: "near=%.1f,%.1f,%d&max_age=%d", at.lat, at.lon, nm, maxAge)
        guard let url = parts.url,
              let headers = try? RelayIdentity.headers(method: "GET", path: path, body: Data()) else { return (0, Data(), nil) }
        // The relay gives FlyItalyADSB 5 s, and answers from its copy after that.
        var req = URLRequest(url: url, timeoutInterval: 10)
        req.cachePolicy = .reloadIgnoringLocalCacheData
        for (k, v) in headers { req.setValue(v, forHTTPHeaderField: k) }
        guard let (data, resp) = try? await URLSession.bounded.data(for: req),
              let http = resp as? HTTPURLResponse else { return (0, Data(), nil) }
        return (http.statusCode, data, http.value(forHTTPHeaderField: "Retry-After"))
    }

    /// Where turbulence is forecast, all of it, the same for every asker
    /// (#256): signed, with no place and no flight in it. nil when there is
    /// no answer; the seconds to wait are the relay's Retry-After.
    func turbulence() async -> (forecast: TurbulenceForecast?, retryAfter: Double?) {
        let path = "/v1/net/turbulence"
        guard let base = Self.baseURL, let url = URL(string: path, relativeTo: base),
              let headers = try? RelayIdentity.headers(method: "GET", path: path, body: Data()) else { return (nil, nil) }
        var req = URLRequest(url: url, timeoutInterval: 15)
        req.cachePolicy = .reloadIgnoringLocalCacheData
        for (k, v) in headers { req.setValue(v, forHTTPHeaderField: k) }
        guard let (data, resp) = try? await URLSession.bounded.data(for: req), let http = resp as? HTTPURLResponse else { return (nil, nil) }
        guard http.statusCode == 200 else { return (nil, http.value(forHTTPHeaderField: "Retry-After").flatMap(Double.init)) }
        return (TurbulenceForecast.read(data), nil)
    }

    /// What a search for one aircraft came to (#219).
    enum Find {
        /// Seen: the aircraft as the network's aircraft are read, and when
        /// the relay's copy of it was made.
        case found(NetworkFeed.Item, at: Date)
        /// Not in the air, not seen right now, or not to be shown: the relay
        /// answers all three the same way.
        case notSeen
        /// Nothing may be asked just now (busy, the allowance used, not set
        /// up) or no answer came: the relay's Retry-After, if any, in seconds.
        case unavailable(retryAfter: Double?)
    }

    /// One aircraft anywhere the network sees it, by its tail number (`reg`,
    /// upper case, no dash) or its address (`hex`), exactly one of them
    /// (#219). Signed as the network's aircraft are (`aircraft(around:)`), so
    /// any signed phone may ask, paired with a radar or not. The signature
    /// covers the path, not the query. Asked once for each search: nothing
    /// here asks again.
    func find(reg: String) async -> Find { await find(["reg": reg]) }
    func find(hex: String) async -> Find { await find(["hex": hex]) }

    private func find(_ by: [String: String]) async -> Find {
        let path = "/v1/net/find"
        guard by.count == 1, var parts = Self.baseURL.flatMap({ URLComponents(url: $0, resolvingAgainstBaseURL: false) }) else { return .unavailable(retryAfter: nil) }
        parts.path = path
        parts.queryItems = by.map { URLQueryItem(name: $0.key, value: $0.value) }
        guard let url = parts.url,
              let headers = try? RelayIdentity.headers(method: "GET", path: path, body: Data()) else { return .unavailable(retryAfter: nil) }
        // the relay gives FlyItalyADSB 5 s, as for the network's aircraft
        var req = URLRequest(url: url, timeoutInterval: 10)
        req.cachePolicy = .reloadIgnoringLocalCacheData
        for (k, v) in headers { req.setValue(v, forHTTPHeaderField: k) }
        guard let (data, resp) = try? await URLSession.bounded.data(for: req),
              let http = resp as? HTTPURLResponse else { return .unavailable(retryAfter: nil) }
        switch http.statusCode {
        case 200:
            guard let f = NetworkFeed.found(data) else { return .notSeen }
            return .found(f.item, at: f.at)
        case 400:
            // not a tail number or an address the relay can read: nothing seen
            return .notSeen
        default:
            return .unavailable(retryAfter: NetworkFeed.retryAfterSeconds(http.value(forHTTPHeaderField: "Retry-After")))
        }
    }

    /// Routes for up to 100 callsigns (#118): the relay looks them up in
    /// Virtual Radar Server's standing data, which only the relay fetches.
    /// Callsigns only, never a position. Any signed phone may ask, paired
    /// with a radar or not. The status is 0 when the relay never answered;
    /// `retryAfter` is the relay's Retry-After header, if any.
    func routes(_ callsigns: [String]) async -> (status: Int, data: Data, retryAfter: String?) {
        let path = "/v1/routes"
        guard let base = Self.baseURL, let body = try? JSONSerialization.data(withJSONObject: ["callsigns": callsigns]),
              let headers = try? RelayIdentity.headers(method: "POST", path: path, body: body) else { return (0, Data(), nil) }
        var req = URLRequest(url: base.appendingPathComponent(String(path.dropFirst())))
        req.httpMethod = "POST"
        req.timeoutInterval = 10      // not iOS's 60 s: the batch's callsigns wait on it (#86)
        req.httpBody = body
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        for (k, v) in headers { req.setValue(v, forHTTPHeaderField: k) }
        guard let (data, resp) = try? await URLSession.bounded.data(for: req),
              let http = resp as? HTTPURLResponse else { return (0, Data(), nil) }
        return (http.statusCode, data, http.value(forHTTPHeaderField: "Retry-After"))
    }

    /// Flight times and flight search (docs/flight-lookups.md): one of the
    /// relay's four questions, signed by this phone. The relay asks the
    /// flight service itself, only for its maintainer's own phones. The
    /// body holds only the question's own keys (FlightLookupClient), never a
    /// position. The status is 0 when the relay never answered;
    /// `retryAfter` is the relay's Retry-After header, if any.
    func flights(_ body: [String: Any]) async -> (status: Int, data: Data, retryAfter: String?) {
        let path = "/v1/flights"
        guard let base = Self.baseURL, let data = try? JSONSerialization.data(withJSONObject: body),
              let headers = try? RelayIdentity.headers(method: "POST", path: path, body: data) else { return (0, Data(), nil) }
        var req = URLRequest(url: base.appendingPathComponent(String(path.dropFirst())))
        req.httpMethod = "POST"
        req.timeoutInterval = 12      // the relay gives the flight service 5 s
        req.cachePolicy = .reloadIgnoringLocalCacheData
        req.httpBody = data
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        for (k, v) in headers { req.setValue(v, forHTTPHeaderField: k) }
        guard let (answer, resp) = try? await URLSession.bounded.data(for: req),
              let http = resp as? HTTPURLResponse else { return (0, Data(), nil) }
        return (http.statusCode, answer, http.value(forHTTPHeaderField: "Retry-After"))
    }

    private func send(_ method: String, _ path: String, _ payload: [String: Any]?) async throws -> Data {
        guard let base = Self.baseURL else { throw Failure(message: Self.missing, reason: "no_relay") }
        let body = try payload.map { try JSONSerialization.data(withJSONObject: $0) } ?? Data()
        var req = URLRequest(url: base.appendingPathComponent(String(path.dropFirst())))
        req.httpMethod = method
        req.timeoutInterval = 15
        if method != "GET" {
            req.httpBody = body
            req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        }
        for (k, v) in try RelayIdentity.headers(method: method, path: path, body: body) {
            req.setValue(v, forHTTPHeaderField: k)
        }
        let data: Data
        let response: URLResponse
        do {
            (data, response) = try await URLSession.bounded.data(for: req)
        } catch {
            throw Failure(message: "Could not reach the StratoScan service. Check your connection.")
        }
        let status = (response as? HTTPURLResponse)?.statusCode ?? 0
        guard (200..<300).contains(status) else {
            let said = try? JSONSerialization.jsonObject(with: data) as? [String: Any]
            throw Failure(message: said?["error"] as? String ?? "The StratoScan service said no (HTTP \(status)).", status: status,
                          reason: said?["reason"] as? String)
        }
        return data
    }
}
