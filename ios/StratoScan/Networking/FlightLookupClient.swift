import Foundation

/// Flight times and flight search, from the StratoScan relay's POST
/// /v1/flights (docs/flight-lookups.md). The relay asks AeroDataBox through
/// its maintainer's own free account, only for the maintainer's own phones,
/// and keeps nothing of the answer: each is passed through and forgotten.
/// Any other phone is told 403 `not_enabled`, and "Add a flight" is then the
/// form with the free route lookup. The phone never talks to the flight
/// service. A body holds only `ask`, `number`, `date`, `by`, `from`, `to`,
/// `part` and `for`: never a position, a note, a role or a watch.
///
/// Owned by RadarViewModel (`flightClient`). When it cannot be used
/// (`available` false), "Add a flight" is the form with the route from VRS,
/// as before.
///
/// What it keeps: the relay's last status, as one word and the reach in
/// days (never a flight), between launches; answers for about a minute, for
/// this session only, so going back to a screen draws at once; and how long
/// the relay asked it to wait (Retry-After, `resets`), in memory. It logs
/// nothing.
@MainActor
final class FlightLookupClient: ObservableObject {
    enum Outcome: Equatable {
        case answer(FlightSearch.Answer)
        /// The relay's words as they can be shown, its reason, and when to ask again.
        case refused(reason: String, words: String, retryAfter: Int?, resets: Int?, resumes: String?)
        /// 403: this phone may not look up flights.
        case notEnabled
        /// No connection, no answer in time, or one that made no sense.
        case noAnswer
    }

    enum Status: Equatable {
        /// Never asked, or forgotten.
        case unknown
        case enabled(route: Bool, nearOnly: Bool, daysAhead: Int)
        /// Asked, and the relay could not look up flights (its words).
        case unavailable(String)
        case notEnabled
    }

    /// Where the last status is remembered between launches: one word and the reach, never a flight.
    static let statusKey = "stratoscan.flightStatus"
    /// The least time between two status asks, seconds.
    static let statusEveryS = 600
    /// How long an answer is kept for this session, seconds.
    static let answerKeepS = 60
    /// The least wait after the relay said it was busy, seconds.
    static let busyLeastS = 5
    /// The reach when the relay has not said it (its default).
    static let defaultDaysAhead = 180
    /// The only keys a body may hold.
    static let bodyKeys: Set<String> = ["ask", "number", "date", "by", "from", "to", "part", "for"]
    /// The words for a relay that could not look up flights, when it gave none.
    static let unavailableWords = "Flight times aren't set up on this relay."

    /// The last status the relay gave; remembered.
    @Published private(set) var status: Status = .unknown

    /// Whether a radar is paired; kept current by whoever owns the client.
    @Published var hasRadar = false

    typealias Send = ([String: Any]) async -> (status: Int, data: Data, retryAfter: String?)

    private let defaults: UserDefaults
    private let send: Send
    private let clock: () -> Int
    private let isDemo: () -> Bool

    /// When the status was last asked (this session only).
    private var statusAskedAt: Int?
    private var statusAsking = false
    /// Waits the relay asked for: "status", "all" or "route", until when, and what to say meanwhile.
    private var holds: [String: (until: Int, outcome: Outcome)] = [:]
    /// Answers kept for a minute, by question.
    private var answers: [String: (at: Int, outcome: Outcome)] = [:]
    /// One question asked once at a time.
    private var inflight: [String: Task<Outcome, Never>] = [:]

    init(defaults: UserDefaults = .standard,
         send: @escaping Send = { await RelayClient().flights($0) },
         clock: @escaping () -> Int = { Int(Date().timeIntervalSince1970) },
         isDemo: @escaping () -> Bool = { DemoFeed.isOn }) {
        self.defaults = defaults
        self.send = send
        self.clock = clock
        self.isDemo = isDemo
        status = Self.remembered(defaults)
    }

    /// The Settings switch "Look up flight times" (on when never set), in an
    /// app that has them at all.
    var switchOn: Bool { FlightSearch.looksUpTimes && (defaults.object(forKey: FlightSearch.timesSwitchKey) as? Bool ?? true) }

    /// Search is offered: the Settings switch, a radar, not the demo, and a
    /// remembered enabled status.
    var available: Bool {
        guard switchOn, hasRadar, !isDemo() else { return false }
        if case .enabled = status { return true }
        return false
    }

    /// How far ahead the lookups reach, in days.
    var daysAhead: Int {
        if case let .enabled(_, _, days) = status { return days }
        return Self.defaultDaysAhead
    }

    /// Route search is on (off at the relay's first stop).
    var routeOn: Bool {
        if case let .enabled(route, _, _) = status { return route }
        return false
    }

    /// Only flights within about a day and a half are looked up for now.
    var nearOnly: Bool {
        if case let .enabled(_, near, _) = status { return near }
        return false
    }

    /// Ask the relay's status, at most every `statusEveryS` unless forced,
    /// and never sooner than the relay's own Retry-After. Nothing is asked
    /// with the switch off, in the demo, or with no radar paired.
    func refreshStatus(force: Bool = false) async {
        guard switchOn, !isDemo(), hasRadar, !statusAsking else { return }
        let now = clock()
        if let hold = holds["status"], now < hold.until { return }
        if !force, let at = statusAskedAt, now - at < Self.statusEveryS { return }
        statusAsking = true
        defer { statusAsking = false }
        statusAskedAt = now
        let r = await send(["ask": "status"])
        switch r.status {
        case 200:
            guard let s = try? JSONDecoder().decode(FlightSearch.StatusAnswer.self, from: r.data) else { return }
            setStatus(s.enabled ? .enabled(route: s.route, nearOnly: s.nearOnly, daysAhead: s.daysAhead)
                                : .unavailable(Self.unavailableWords))
        case 0:
            return
        default:
            guard let refusal = try? JSONDecoder().decode(FlightSearch.Refusal.self, from: r.data) else { return }
            let outcome = refused(refusal, status: r.status, retryAfter: r.retryAfter, ask: "status")
            if let wait = Self.seconds(r.retryAfter), wait > 0 {
                holds["status"] = (clock() + wait, outcome)
            }
        }
    }

    /// Forget the remembered status (the phone may no longer look up
    /// flights), and every answer kept for the session.
    func forget() {
        status = .unknown
        defaults.removeObject(forKey: Self.statusKey)
        answers = [:]
        statusAskedAt = nil
    }

    /// One flight on one day. `by` is "number" or "callsign"; `forWatch` marks a saved flight's refresh.
    func find(number: String, date: String, by: String, forWatch: Bool) async -> Outcome {
        var body: [String: Any] = ["ask": "find", "number": Self.compact(number), "date": date, "by": by]
        if forWatch { body["for"] = "watch" }
        return await ask(body, kind: "all", fromCache: !forWatch)
    }

    /// The days a number flies, three either side of `date`.
    func days(number: String, date: String) async -> Outcome {
        await ask(["ask": "days", "number": Self.compact(number), "date": date], kind: "all", fromCache: true)
    }

    /// Nonstop departures from one airport to another. `date` is nil only for part "rest".
    func route(from: String, to: String, date: String?, part: String) async -> Outcome {
        var body: [String: Any] = ["ask": "route", "from": from.uppercased(), "to": to.uppercased(), "part": part]
        if part != "rest", let date { body["date"] = date }
        return await ask(body, kind: "route", fromCache: true)
    }

    // MARK: - Asking

    private func ask(_ question: [String: Any], kind: String, fromCache: Bool) async -> Outcome {
        guard switchOn, !isDemo() else { return .noAnswer }
        if status == .notEnabled { return .notEnabled }
        let body = question.filter { Self.bodyKeys.contains($0.key) }
        let key = Self.key(body)
        let now = clock()
        for k in ["all", kind] {
            if let hold = holds[k], now < hold.until { return Self.waiting(hold.outcome, left: hold.until - now) }
        }
        if fromCache, let kept = answers[key], now - kept.at < Self.answerKeepS { return kept.outcome }
        if let running = inflight[key] { return await running.value }
        let task = Task { () -> Outcome in
            let r = await self.send(body)
            return self.answered(r, ask: body["ask"] as? String ?? "", kind: kind)
        }
        inflight[key] = task
        let outcome = await task.value
        inflight[key] = nil
        if case .answer = outcome { answers[key] = (clock(), outcome) }
        return outcome
    }

    private func answered(_ r: (status: Int, data: Data, retryAfter: String?), ask: String, kind: String) -> Outcome {
        if r.status == 200 {
            guard let a = try? JSONDecoder().decode(FlightSearch.Answer.self, from: r.data) else { return .noAnswer }
            return .answer(a)
        }
        guard r.status != 0, let refusal = try? JSONDecoder().decode(FlightSearch.Refusal.self, from: r.data) else {
            return .noAnswer
        }
        return refused(refusal, status: r.status, retryAfter: r.retryAfter, ask: ask)
    }

    /// What a refusal means here: the remembered status, and how long to wait.
    private func refused(_ f: FlightSearch.Refusal, status http: Int, retryAfter header: String?, ask: String) -> Outcome {
        if http == 403 || f.reason == "not_enabled" {
            setStatus(.notEnabled)
            answers = [:]
            return .notEnabled
        }
        let now = clock()
        let wait = Self.seconds(header)
        let outcome = Outcome.refused(reason: f.reason, words: f.error, retryAfter: wait, resets: f.resets, resumes: f.resumes)
        switch f.reason {
        case "unconfigured":
            setStatus(.unavailable(f.error))
            holds["all"] = (now + (wait ?? 3600), outcome)
        case "busy":
            holds["all"] = (now + max(Self.busyLeastS, wait ?? 60), outcome)
        case "quota":
            if ask == "route" {
                holds["route"] = (now + (wait ?? 3600), outcome)
                if case let .enabled(_, near, days) = status { setStatus(.enabled(route: false, nearOnly: near, daysAhead: days)) }
            } else {
                holds["all"] = (now + (wait ?? 3600), outcome)
            }
        case "near_only":
            if case let .enabled(route, _, days) = status { setStatus(.enabled(route: route, nearOnly: true, daysAhead: days)) }
        case "phone_day":
            let until = f.resets.map { max($0, now + 1) } ?? now + (wait ?? 3600)
            holds["all"] = (until, outcome)
        case "out_of_range":
            if let reach = f.daysAhead, case let .enabled(route, near, _) = status {
                setStatus(.enabled(route: route, nearOnly: near, daysAhead: reach))
            }
        default:
            break   // bad_request, not_available, too_long: nothing to wait for
        }
        return outcome
    }

    // MARK: - The remembered status

    private func setStatus(_ s: Status) {
        status = s
        let word: String
        switch s {
        case .unknown:
            defaults.removeObject(forKey: Self.statusKey)
            return
        case let .enabled(route, near, _): word = near ? "near_only" : (route ? "enabled" : "route_paused")
        case .unavailable: word = "unavailable"
        case .notEnabled: word = "not_enabled"
        }
        var kept: [String: Any] = ["word": word]
        if case let .enabled(_, _, days) = s { kept["daysAhead"] = days }
        defaults.set(kept, forKey: Self.statusKey)
    }

    private static func remembered(_ defaults: UserDefaults) -> Status {
        guard let kept = defaults.dictionary(forKey: statusKey), let word = kept["word"] as? String else { return .unknown }
        let days = kept["daysAhead"] as? Int ?? defaultDaysAhead
        switch word {
        case "enabled": return .enabled(route: true, nearOnly: false, daysAhead: days)
        case "route_paused": return .enabled(route: false, nearOnly: false, daysAhead: days)
        case "near_only": return .enabled(route: false, nearOnly: true, daysAhead: days)
        case "unavailable": return .unavailable(unavailableWords)
        case "not_enabled": return .notEnabled
        default: return .unknown
        }
    }

    // MARK: - Helpers

    /// Spaces and dashes out, upper case: "xx 0123" is "XX0123" (the relay drops the zeros).
    private static func compact(_ number: String) -> String {
        number.uppercased().filter { $0 != " " && $0 != "-" }
    }

    private static func seconds(_ header: String?) -> Int? {
        header.flatMap { Int($0.trimmingCharacters(in: .whitespaces)) }.map { max(0, $0) }
    }

    /// The question as one string, so the same question is the same key.
    private static func key(_ body: [String: Any]) -> String {
        body.filter { $0.key != "for" }.sorted { $0.key < $1.key }.map { "\($0.key)=\($0.value)" }.joined(separator: "&")
    }

    /// A refusal still being waited out, with the seconds left.
    private static func waiting(_ o: Outcome, left: Int) -> Outcome {
        if case let .refused(reason, words, _, resets, resumes) = o {
            return .refused(reason: reason, words: words, retryAfter: left, resets: resets, resumes: resumes)
        }
        return o
    }
}
