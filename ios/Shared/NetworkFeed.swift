import Foundation

/// Whose data the network's aircraft are, and its license. The relay sends it
/// with every answer, so a change of service needs no new app; FlyItalyADSB
/// until it has said otherwise (2026-12-11, #127, #128).
struct NetworkCredit: Codable, Equatable {
    let name: String
    let url: String
    let credit: String
    let license: String
    let licenseURL: String

    enum CodingKeys: String, CodingKey { case name, url, credit, license; case licenseURL = "license_url" }

    static let standard = NetworkCredit(name: "FlyItalyADSB", url: "https://flyitalyadsb.com",
                                        credit: "Flight data: FlyItalyADSB (flyitalyadsb.com), CC BY-SA 4.0",
                                        license: "CC BY-SA 4.0",
                                        licenseURL: "https://creativecommons.org/licenses/by-sa/4.0/")

    /// Fit to show: something in every field, none of it long, links https.
    private var isSound: Bool {
        [name, url, credit, license, licenseURL].allSatisfy { !$0.isEmpty && $0.count <= 200 }
            && [url, licenseURL].allSatisfy { URL(string: $0)?.scheme == "https" }
    }

    private static let key = "stratoscan.networkSource"
    private static let lock = NSLock()
    private static var kept: NetworkCredit?

    static var current: NetworkCredit {
        lock.withLock {
            if let kept { return kept }
            let saved = UserDefaults.standard.data(forKey: key).flatMap { try? JSONDecoder().decode(NetworkCredit.self, from: $0) }
            let c = saved.flatMap { $0.isSound ? $0 : nil } ?? standard
            kept = c
            return c
        }
    }

    static func keep(_ c: NetworkCredit?) {
        guard let c, c.isSound, c != current else { return }
        lock.withLock { kept = c }
        if let d = try? JSONEncoder().encode(c) { UserDefaults.standard.set(d, forKey: key) }
    }
}

/// The public network's aircraft around a point: around the phone when it is
/// away from the radar or has none, and around wherever the view has been
/// panned to (roadmap 2.13, 2.21, 2.23).
///
/// They come from FlyItalyADSB, which only the StratoScan relay asks
/// (2026-12-11, #127, #128): the app asked adsb.lol itself before, which is
/// not meant for an app many people run. Any phone may ask the relay, paired
/// with a radar or not, and nothing else is asked when it has no answer.
///
/// The relay is told an area, not a place: the middle rounded to 0.5 degrees,
/// about 30 miles at most, which is enough to find the sky's aircraft. Its
/// answer is cut to the view here, on the phone.
///
/// A view near the owner's radar is asked of the radar first (#88,
/// 2026-10-26): it keeps the aircraft it fetched for its own screen. Only the
/// view's middle goes to it, rounded to about 5 km.
enum NetworkFeed {
    static let minRadiusNm = 25.0

    /// For the owner's own radar: about 5 km.
    static func rounded(_ c: Coordinate) -> Coordinate {
        Coordinate(lat: (c.lat * 20).rounded() / 20, lon: (c.lon * 20).rounded() / 20)
    }

    /// For the relay, which refuses anything finer. (The + 0 makes -0 plain 0.)
    static func area(_ c: Coordinate) -> Coordinate {
        Coordinate(lat: (c.lat * 2).rounded() / 2 + 0, lon: (c.lon * 2).rounded() / 2 + 0)
    }
    /// The farthest `area` moves a middle: 0.25 degrees each way is 21.2 nm.
    /// Always added whole to the reach asked for. The real distance would
    /// tell the relay how far from the rounded middle the phone is.
    static let areaSlackNm = 22.0
    /// The widest disc the relay answers for.
    static let relayMaxNm = 269.0

    // A view wider than one disc (the owner's ask, 2026-10-08): several discs on
    // a square grid spaced so they leave no gap, at most 3 x 3 of them covering
    // the middle of the view; the rest of a continent stays empty, and the
    // footer says how far the picture reaches. Asked for less often than one
    // disc, since it is up to nine questions at once. The spacing leaves room
    // for the flat grid being stretched toward the equator.
    //
    // The grid is laid from the rounded middle (`area`), never the view's own:
    // nine discs each rounded for itself told the relay together where the
    // phone was to about a tenth of that area (review, 2026-12-11). The view
    // may sit a quarter of a degree off the grid's middle, so it is held to
    // that much less (tileSlackNm).
    static let singleUpToNm = 190.0          // a view this far out still fits one disc (x1.3, and the slack, <= 269)
    static let tileSpacingNm = 330.0
    static let tileMaxN = 3
    static let tileSlackNm = 15.0

    /// How old an answer the relay may give: one disc, and a wide view's.
    static let maxAgeS = 15
    static let tiledMaxAgeS = 60

    /// What to ask the relay for a view, and what it then covers.
    struct Plan {
        let centre: Coordinate
        /// Middles already rounded (`area`), and reaches in whole nm.
        let discs: [(at: Coordinate, nm: Int)]
        let coveredNm: Double
        var isTiled: Bool { discs.count > 1 }

        /// Within the view, not only in a disc, which is wider.
        func holds(_ lat: Double, _ lon: Double) -> Bool {
            if !isTiled { return NetLattice.nm(centre.lat, centre.lon, lat, lon) <= coveredNm }
            let o = Geo.localOffset(of: Coordinate(lat: lat, lon: lon), from: centre)
            return abs(o.east) <= coveredNm && abs(o.north) <= coveredNm
        }

        /// This plan's view is still inside what `other` asked for, so there
        /// is no need to ask again before the time is up. A wide view has to
        /// move a good way (a quarter of the spacing).
        func isWithin(_ other: Plan, halfNm: Double) -> Bool {
            let need = min(halfNm, coveredNm)
            guard need <= other.coveredNm + 1 else { return false }
            let moved = NetLattice.nm(centre.lat, centre.lon, other.centre.lat, other.centre.lon)
            return moved <= max(other.coveredNm - need, other.isTiled ? NetworkFeed.tileSpacingNm / 4 : 1)
        }
    }

    /// Where to ask for a view `halfNm` out from `centre`: one disc round the
    /// middle while it fits, else an n x n grid of discs (n <= 3) covering
    /// the middle.
    static func discs(around centre: Coordinate, halfNm: Double) -> Plan {
        if halfNm <= singleUpToNm {
            let reach = max(minRadiusNm, halfNm * 1.3)
            return Plan(centre: centre, discs: [(area(centre), Int(min(relayMaxNm, (reach + areaSlackNm).rounded(.up))))], coveredNm: reach)
        }
        let n = max(2, min(tileMaxN, Int((2 * (halfNm + tileSlackNm) / tileSpacingNm).rounded(.up))))
        let mid = area(centre)
        // Steps from the middle in whole half degrees, so nothing is rounded
        // again: rows inward (two rows are 2.5 degrees out, not 2.75),
        // columns to the nearest.
        let out = Double(n - 1) / 2 * tileSpacingNm
        let row = (out / 60 * 2).rounded(.down) / 2
        let column = (out / (60 * cos(min(85, abs(mid.lat)) * .pi / 180)) * 2).rounded() / 2
        var discs: [(at: Coordinate, nm: Int)] = []
        for j in 0..<n {
            for i in 0..<n {
                let lat = max(-85, min(85, mid.lat + (Double(2 * j) / Double(n - 1) - 1) * row))
                var lon = mid.lon + (Double(2 * i) / Double(n - 1) - 1) * column
                if lon > 180 { lon -= 360 } else if lon < -180 { lon += 360 }
                let at = area(Coordinate(lat: lat, lon: lon))
                if !discs.contains(where: { $0.at == at }) { discs.append((at, Int(relayMaxNm))) }
            }
        }
        return Plan(centre: centre, discs: discs, coveredNm: Double(n) * tileSpacingNm / 2 - tileSlackNm)
    }

    /// Between a wide view's questions, and before one more try after no answer.
    static let paceSeconds = 0.2
    static let retrySeconds = 2.5
    /// A view of several discs gets this long in all (#86, 2026-10-26). Discs
    /// not asked by then are left out of this look.
    static let viewBudgetSeconds = 25.0

    struct Extra { let hex: String; let r: String?; let t: String? }
    /// One aircraft: as reported, the registration and type the network
    /// knows, and when it was where it is said to be, by this phone's clock.
    struct Item { let raw: RawAircraft; let extra: Extra; let reportedAt: Date }

    /// One look at a view.
    struct Look {
        /// nil when nothing answered: what is on screen stays until it is too old.
        var aircraft: [Item]?
        /// The relay said to come back later (429, 503).
        var busy = false
        /// Some of a wide view's discs are missing.
        var partial = false
        /// From the owner's radar, which may be asked more often.
        var fromRadar = false
        /// A watch's question only (`quiet: .watch`), when `busy`: the
        /// month's allowance is used up, and how long the relay said to
        /// wait, in seconds (nothing when it did not say). When the question
        /// was not sent at all, the time still left of the wait.
        var quota = false
        var retryAfterS: Double? = nil
    }

    /// Whose wait a refusal sets. `.view` is the map's and Sky view's, shared
    /// by every view. `.watch` is a watched flight's own (#164): a refused
    /// watch question never silences the map.
    enum Quiet { case view, watch }

    /// The aircraft over a view: from the owner's radar when `radar` (its
    /// place, while it answers) is near enough and it has them (#88); else
    /// every disc of the plan from the relay, one after another, merged by
    /// hex, the newest report first. A disc with no answer twice is left out.
    ///
    /// `maxAge` asks the relay for a copy no older than that many seconds
    /// (nothing: the view's own ages), and `quiet` says whose wait a refusal
    /// sets. A watch's question is never asked of the radar.
    static func fetchView(around centre: Coordinate, halfNm: Double, radar: Coordinate?,
                          maxAge: Int? = nil, quiet: Quiet = .view) async -> Look {
        if quiet == .view, let radar, nearRadar(centre, halfNm: halfNm, radar: radar),
           let got = await fromRadar(around: centre, halfNm: halfNm) {
            return Look(aircraft: got, fromRadar: true)
        }
        let plan = discs(around: centre, halfNm: halfNm)
        let deadline = Date().addingTimeInterval(viewBudgetSeconds)
        var merged: [String: Item] = [:]
        var answered = 0
        var look = Look()
        for (i, d) in plan.discs.enumerated() {
            if i > 0 { try? await Task.sleep(for: .seconds(paceSeconds)) }
            if Date() >= deadline || Task.isCancelled { break }
            var got = await fromRelay(d.at, nm: d.nm, plan: plan, maxAge: maxAge, quiet: quiet)
            if case .failed = got, plan.isTiled, Date().addingTimeInterval(retrySeconds) < deadline {
                try? await Task.sleep(for: .seconds(retrySeconds))
                got = await fromRelay(d.at, nm: d.nm, plan: plan, maxAge: maxAge, quiet: quiet)
            }
            if case .busy = got { look.busy = true; break }      // the rest would only be refused too
            if case .refused(let quota, let retryAfterS) = got {
                look.busy = true; look.quota = quota; look.retryAfterS = retryAfterS
                break
            }
            guard case .list(let list) = got else { continue }
            answered += 1
            for item in list where merged[item.raw.hex].map({ $0.reportedAt < item.reportedAt }) ?? true { merged[item.raw.hex] = item }
        }
        if answered > 0 { look.aircraft = Array(merged.values) }
        look.partial = answered < plan.discs.count
        return look
    }

    /// The aircraft around the phone, for Sky view: from the relay, never the
    /// radar, which isn't told where the phone is.
    static func fetch(around me: Coordinate) async -> Look {
        await fetchView(around: me, halfNm: 1, radar: nil)      // the smallest view: minRadiusNm
    }

    // ---- an answer ----

    /// One aircraft of an answer, read once. One that doesn't parse costs
    /// only itself.
    private struct Entry: Decodable {
        let raw: RawAircraft?
        let r: String?, t: String?, reg: String?, type: String?
        enum CodingKeys: String, CodingKey { case r, t, reg, type }
        init(from decoder: Decoder) throws {
            raw = try? RawAircraft(from: decoder)
            let c = try? decoder.container(keyedBy: CodingKeys.self)
            func text(_ k: CodingKeys) -> String? { (try? c?.decodeIfPresent(String.self, forKey: k)) ?? nil }
            r = text(.r); t = text(.t); reg = text(.reg); type = text(.type)
        }
    }
    private struct Credit: Decodable {
        let value: NetworkCredit?
        init(from decoder: Decoder) throws { value = try? NetworkCredit(from: decoder) }
    }
    /// The relay's answer, or the radar's, which also says how many discs are
    /// still on their way ("pending") and how long ago it fetched ("fetched").
    private struct Answer: Decodable {
        let ac: [Entry]?
        let source: Credit?
        let pending: Int?
        let fetched: Double?
    }

    /// The relay's answer to a search for one aircraft by its tail number or
    /// address (GET /v1/net/find, #219), read as a view's answer is: the
    /// same slim aircraft, and when the relay's copy of it was made (`at`,
    /// ms). Its `seen_pos` is as of that copy. Nothing when it is not a found
    /// aircraft with a position: not seen, hidden and unreadable are all
    /// the relay's "found": false, and read the same here.
    static func found(_ data: Data, now: Date = Date()) -> (item: Item, at: Date)? {
        struct Found: Decodable { let found: Bool?; let aircraft: Entry?; let at: Double?; let source: Credit? }
        guard let f = try? JSONDecoder().decode(Found.self, from: data), f.found == true,
              let e = f.aircraft, let a = e.raw, !PublicBuild.leavesOut(a.hex, dbFlags: a.dbFlags),
              a.lat != nil, a.lon != nil else { return nil }
        NetworkCredit.keep(f.source?.value)
        // never later than this phone's clock: a copy can't be from the future
        let copied = min(now, f.at.map { Date(timeIntervalSince1970: $0 / 1000) } ?? now)
        return (Item(raw: a, extra: Extra(hex: a.hex, r: e.r, t: e.t), reportedAt: copied.addingTimeInterval(-max(0, a.seenPos ?? 0))),
                copied)
    }

    /// The aircraft of an answer that are in the view. Its `seen_pos` is as
    /// of the answer, the relay's and the radar's alike.
    private static func items(_ entries: [Entry], plan: Plan, names: (Entry) -> (String?, String?)) -> [Item] {
        let now = Date()
        return entries.compactMap { e in
            guard let a = e.raw, !PublicBuild.leavesOut(a.hex, dbFlags: a.dbFlags),
                  let lat = a.lat, let lon = a.lon, plan.holds(lat, lon) else { return nil }
            let (r, t) = names(e)
            return Item(raw: a, extra: Extra(hex: a.hex, r: r, t: t),
                        reportedAt: now.addingTimeInterval(-max(0, a.seenPos ?? 0)))
        }
    }

    // ---- the relay ----

    /// Set by the app (not the widget or the Watch: only the app holds the
    /// phone's relay key): the aircraft within `nm` of `at`, no older than
    /// `maxAge` seconds. Status 0 when the relay never answered.
    typealias RelayAsk = @Sendable (_ at: Coordinate, _ nm: Int, _ maxAge: Int) async -> (status: Int, data: Data, retryAfter: String?)
    static var relay: RelayAsk? {
        get { lock.withLock { relayHook } }
        set { lock.withLock { relayHook = newValue } }
    }
    private static let lock = NSLock()
    private static var relayHook: RelayAsk?

    /// After a refusal the relay is left alone as long as its Retry-After
    /// says, 15 s when it doesn't, and twice as long after each refusal in a
    /// row, up to two minutes. Every view shares this: the map and Sky view.
    static let refusedSeconds = 15.0
    static let refusedMaxSeconds = 120.0
    /// The most a Retry-After is believed: a month's quota may be raised.
    static let retryAfterMaxSeconds = 600.0
    private static var refusals = 0
    private static var quietUntil = Date.distantPast

    static func refusedWait(_ refusals: Int, retryAfter: String?) -> TimeInterval {
        let said = retryAfter.flatMap { Double($0.trimmingCharacters(in: .whitespaces)) }.flatMap { $0 > 0 ? min($0, retryAfterMaxSeconds) : nil }
        let doubled = (said ?? refusedSeconds) * pow(2, Double(min(max(refusals, 1), 10) - 1))
        return max(said ?? 0, min(refusedMaxSeconds, doubled))
    }

    // A watched flight's questions (`quiet: .watch`, #164) keep a wait of
    // their own. A refused one never adds to the count above or moves
    // `quietUntil`, so it cannot silence the map or Sky view; an answered one
    // does not clear them either. While the views have been told to wait, a
    // watch waits too: the relay would only refuse it.
    //
    // The watches' own pace (WatchBudget) waits at least five minutes after
    // a refusal. This is only what the relay itself said, so that nothing is
    // sent sooner whoever asks: its Retry-After, 15 s when it gave none, an
    // hour at most (a month's allowance used up says days).
    static let watchRetryAfterMaxSeconds = 3600.0
    private static var watchQuietUntil = Date.distantPast

    /// What a refusal's Retry-After says, in seconds: nothing when it is
    /// missing or not a time to wait.
    static func retryAfterSeconds(_ retryAfter: String?) -> Double? {
        retryAfter.flatMap { Double($0.trimmingCharacters(in: .whitespaces)) }.flatMap { $0 > 0 && $0.isFinite ? $0 : nil }
    }

    /// The relay's reason for a refusal is "quota": the month's allowance is
    /// used up (relay/src/aircraft.js).
    private struct Refusal: Decodable { let reason: String? }
    static func saysQuota(_ data: Data) -> Bool {
        (try? JSONDecoder().decode(Refusal.self, from: data))?.reason == "quota"
    }

    /// `.busy` is a view's refusal, which every view shares. `.refused` is a
    /// watch's own: whether the month's allowance is used up, and how long
    /// the relay said to wait (or how long is left of a wait already set).
    private enum RelayAnswer { case list([Item]), busy, refused(quota: Bool, retryAfterS: Double?), failed }

    private static func fromRelay(_ at: Coordinate, nm: Int, plan: Plan, maxAge: Int? = nil, quiet: Quiet = .view) async -> RelayAnswer {
        guard let ask = relay else { return .failed }
        let age = maxAge ?? (plan.isTiled ? tiledMaxAgeS : maxAgeS)
        if quiet == .watch {
            // not asked while the views wait, or while a watch was told to
            let left = lock.withLock { max(quietUntil, watchQuietUntil).timeIntervalSinceNow }
            if left > 0 { return .refused(quota: false, retryAfterS: left) }
        } else if lock.withLock({ Date() < quietUntil }) {
            return .busy
        }
        let got = await ask(at, nm, age)
        switch got.status {
        case 200:
            guard let answer = try? JSONDecoder().decode(Answer.self, from: got.data), let ac = answer.ac else { return .failed }
            if quiet == .view { lock.withLock { refusals = 0; quietUntil = .distantPast } }
            NetworkCredit.keep(answer.source?.value)
            return .list(items(ac, plan: plan) { ($0.r, $0.t) })
        case 429, 503:
            if quiet == .watch {
                let said = retryAfterSeconds(got.retryAfter)
                lock.withLock { watchQuietUntil = Date().addingTimeInterval(min(said ?? refusedSeconds, watchRetryAfterMaxSeconds)) }
                return .refused(quota: saysQuota(got.data), retryAfterS: said)
            }
            lock.withLock {
                refusals += 1
                quietUntil = Date().addingTimeInterval(refusedWait(refusals, retryAfter: got.retryAfter))
            }
            return .busy
        default:
            return .failed
        }
    }

    // ---- the owner's radar (#88) ----

    /// A view whose middle is this near the radar, and narrow enough for one
    /// disc, is asked of the radar first: the discs it fetches for its own
    /// screen are the ones round it.
    static let radarNearNm = 100.0
    /// The radar waits 1 s for a disc (TILE_WAIT_S in network-compare.py),
    /// then answers with whatever it has: an answer later than this isn't
    /// coming, and the relay is asked instead.
    static let radarSeconds: TimeInterval = 5
    /// An answer the radar has kept longer than this is not taken (as long as
    /// it shows a disc's last answer, TILE_KEEP_S): the network's aircraft
    /// are never old ones passed off as live (#86).
    static let radarKeepSeconds = 120.0

    /// The view is near enough to the radar at `radar` to ask it.
    static func nearRadar(_ centre: Coordinate, halfNm: Double, radar: Coordinate) -> Bool {
        halfNm <= singleUpToNm && NetLattice.nm(radar.lat, radar.lon, centre.lat, centre.lon) <= radarNearNm
    }

    /// The view from the owner's radar (network-compare.py's /network/around:
    /// the registration and type are under names of their own), at the
    /// address its polling is using: no look-up of its own, so a radar that
    /// has gone quiet costs the view `radarSeconds` and no more. It gets the
    /// middle rounded to 0.05° and the half-size in whole nm. Whatever it has
    /// is taken, partial or still filling in, kept to the view; nil when it
    /// has nothing to give: refused (429, 503), late, not its answer, too
    /// old, or nothing yet with more on its way.
    static func fromRadar(around centre: Coordinate, halfNm: Double) async -> [Item]? {
        let at = rounded(centre)
        let path = String(format: "/network/around?lat=%.2f&lon=%.2f&half=%d", at.lat, at.lon, max(1, Int(halfNm.rounded())))
        var req = URLRequest(url: APIConfig.url(path), timeoutInterval: radarSeconds)
        req.setValue("1", forHTTPHeaderField: AircraftFeedClient.appHeader)
        req.cachePolicy = .reloadIgnoringLocalCacheData
        guard let (data, resp) = try? await URLSession.radar.data(for: req),
              (resp as? HTTPURLResponse)?.statusCode == 200,
              let answer = try? JSONDecoder().decode(Answer.self, from: data), let ac = answer.ac,
              !(ac.isEmpty && (answer.pending ?? 0) > 0),
              (answer.fetched ?? 0) <= radarKeepSeconds else { return nil }
        return items(ac, plan: discs(around: centre, halfNm: halfNm)) { ($0.reg, $0.type) }
    }
}

extension NetworkFeed.Item {
    /// Its registration: the network's, else the record's own (#219).
    var registration: String? { extra.r ?? raw.reg }
}
