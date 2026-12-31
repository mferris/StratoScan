import Foundation

/// Searching for a flight, and the airline's times for a watched one: the
/// pure half (docs/flight-lookups.md). Everything here is worked out from
/// what is passed in: it reads no clock, keeps nothing, logs nothing and
/// asks nobody. The screens and
/// the tracker call these.
///
/// Times are Unix seconds. A day is "YYYY-MM-DD", as on a ticket: the local
/// day at the airport. Every word is English, as the rest of the app is, so
/// nothing here depends on the phone's language (only `fromPaste` reads the
/// locale, for the order of day and month in "1/10").
enum FlightSearch {
    /// Whether the app has the airline's times (AeroDataBox) at all: their
    /// search, a saved flight's times, and the switch and credit for them.
    /// Off since 2026-12-31: every phone is the same, and nobody is asked.
    static let looksUpTimes = false

    /// The Settings switch "Look up flight times" (on when never set).
    static let timesSwitchKey = "stratoscan.flightTimes"

    // MARK: - What was typed (design 3.2)

    struct AirlineRef: Equatable {
        var iata: String
        var icao: String
        var name: String
    }

    enum Query: Equatable {
        case empty
        /// Search by number: the airline's code, the number, and its name when the table has it.
        case number(code: String, number: String, airline: String?)
        /// Search by callsign, then once more by number.
        case callsign(String)
        /// A number alone: asks for an airline.
        case bare(String)
        /// Airport codes at each end; more than one at an end asks which.
        case route(from: [String], to: [String])
        /// "RDU to": asks where to.
        case from([String])
        /// "to RDU": asks from where.
        case to([String])
        /// An airport alone: asks which way.
        case airportOnly([String])
        /// An aircraft by its tail number (#219): upper case, no dash or spaces.
        case tail(String)
        /// An aircraft by its address: 6 lower-case hex digits.
        case hex(String)
        /// Text that reads as a flight and as an aircraft ("N12345" is
        /// airline N1's flight 2345, and a tail number): both are offered,
        /// never one guessed. `flight` is a number or a callsign, `aircraft`
        /// a tail or an address.
        indirect case either(flight: Query, aircraft: Query)
        case unreadable
    }

    /// The line under the field when nothing could be read.
    static let hint = "Type a flight number, such as XX 123, a tail number, such as N12345, or two airports, such as RDU to QQA."

    /// What the field holds. `airports` turns a word or a code, as typed
    /// (trimmed), into airport codes; nothing when it is no airport.
    static func read(_ typed: String, airlines: [AirlineRef], airports: (String) -> [String]) -> Query {
        let text = typed.trimmingCharacters(in: .whitespacesAndNewlines)
        if text.isEmpty { return .empty }

        // A number, a callsign, or an airline's code and a number.
        let compact = text.uppercased().filter { $0 != " " && $0 != "-" && $0 != "\t" }
        // An aircraft too, when it reads as one (#219): offered beside a flight.
        let aircraft = aircraftReading(text.uppercased(), compact)
        func orAircraft(_ flight: Query) -> Query { aircraft.map { .either(flight: flight, aircraft: $0) } ?? flight }
        if let m = match(#"^0*([0-9]{1,4})$"#, compact), compact.count <= 4 {
            return .bare(m[1])
        }
        if let m = match(#"^([A-Z]{3})0*([0-9]{1,4}[A-Z]{0,2})$"#, compact) {
            return orAircraft(.callsign(m[1] + m[2]))
        }
        if let m = match(#"^([A-Z][A-Z0-9]|[0-9][A-Z])0*([0-9]{1,4}[A-Z]?)$"#, compact) {
            let code = m[1]
            let airline = airlines.first { $0.iata.uppercased() == code }?.name
            let flight = Query.number(code: code, number: m[2], airline: airline)
            // A known airline's code and a number ("AA 1234") is that flight,
            // never also an address made of the same letters and digits.
            if airline != nil, case .hex = aircraft { return flight }
            return orAircraft(flight)
        }
        if let aircraft { return aircraft }
        // "Example Air 123", "example 123": the words before the digits name an airline.
        if let m = match(#"^(.*?[^\s\d-])[\s-]*0*([0-9]{1,4}[A-Za-z]?)$"#, text) {
            let words = fold(m[1])
            if let a = airlines.first(where: { fold($0.name) == words || fold(firstWord($0.name)) == words }) {
                return .number(code: a.iata.uppercased(), number: m[2].uppercased(), airline: a.name)
            }
            return .unreadable
        }
        // Another country's tail without its dash ("GABCD"): only one word,
        // typed in capitals, that is no airport and reads as nothing else, so
        // a town's name such as "Dover" is never taken for one.
        if !text.contains(where: { $0.isWhitespace || $0 == "-" }), text == text.uppercased(),
           let t = undashedTail(compact), airports(text).isEmpty {
            return .tail(t)
        }
        if text.contains(where: \.isNumber) { return .unreadable }

        // Airports, with a direction or two of them.
        let spaced = " " + text.replacingOccurrences(of: "→", with: " to ")
            .replacingOccurrences(of: "->", with: " to ")
            .replacingOccurrences(of: ">", with: " to ") + " "
        let line = spaced.trimmingCharacters(in: .whitespaces)
        func codes(_ s: String) -> [String] {
            let t = s.trimmingCharacters(in: .whitespaces)
            return t.isEmpty ? [] : airports(t)
        }
        if let m = match(#"(?i)^from\s+(.+)$"#, line) {
            let a = codes(m[1]); return a.isEmpty ? .unreadable : .from(a)
        }
        if let m = match(#"(?i)^to\s+(.+)$"#, line) {
            let a = codes(m[1]); return a.isEmpty ? .unreadable : .to(a)
        }
        if let m = match(#"(?i)^(.+?)\s+to$"#, line) {
            let a = codes(m[1]); return a.isEmpty ? .unreadable : .from(a)
        }
        if let m = match(#"(?i)^(.+?)\s+from$"#, line) {
            let a = codes(m[1]); return a.isEmpty ? .unreadable : .to(a)
        }
        if let m = match(#"(?i)^(.+?)\s+to\s+(.+)$"#, line) {
            let a = codes(m[1]), b = codes(m[2])
            return a.isEmpty || b.isEmpty ? .unreadable : .route(from: a, to: b)
        }
        if let m = match(#"(?i)^(.+?)\s+from\s+(.+)$"#, line) {
            let a = codes(m[2]), b = codes(m[1])
            return a.isEmpty || b.isEmpty ? .unreadable : .route(from: a, to: b)
        }
        let alone = codes(line)
        if !alone.isEmpty { return .airportOnly(alone) }
        if let m = match(#"^(\S+)(?:\s*-\s*|\s+)(\S+)$"#, line) {
            let a = codes(m[1]), b = codes(m[2])
            if !a.isEmpty, !b.isEmpty { return .route(from: a, to: b) }
        }
        return .unreadable
    }

    // MARK: - An aircraft by its tail number or address (#219)

    /// A tail number or an address in what was typed, in capitals (`upper`)
    /// and without spaces or dashes (`compact`): a US N-number (N, a digit
    /// 1-9, then up to four more, at most two of them letters and those at
    /// the end, never I or O), a dashed tail ("G-ABCD", "VH-ABC", "JA-123A")
    /// with a letter after the dash, or six hex digits with a digit among
    /// them. Nothing else.
    static func aircraftReading(_ upper: String, _ compact: String) -> Query? {
        if match(#"^N[1-9]([0-9]{0,4}|[0-9]{0,3}[A-HJ-NP-Z]|[0-9]{0,2}[A-HJ-NP-Z]{2})$"#, compact) != nil {
            return .tail(compact)
        }
        let line = upper.trimmingCharacters(in: .whitespaces)
        if let m = match(#"^([A-Z][A-Z0-9]?|[0-9][A-Z])\s*-\s*([A-Z0-9]{1,5})$"#, line), m[2].contains(where: \.isLetter) {
            return .tail(m[1] + m[2])
        }
        if match(#"^[0-9A-F]{6}$"#, compact) != nil, compact.contains(where: \.isNumber) {
            return .hex(compact.lowercased())
        }
        return nil
    }

    /// Nationality marks whose tails are letters after them, as they are
    /// written without the dash: one letter and four letters ("GABCD"), or
    /// two characters and three letters ("VHABC").
    static let undashedOne: Set<String> = ["C", "D", "F", "G", "I", "M"]
    static let undashedTwo: Set<String> = ["VH", "ZK", "EI", "PH", "OO", "HB", "OE", "SE", "LN", "OH", "OY", "EC", "CS", "SP",
                                           "OK", "HA", "ZS", "VT", "TC", "LX", "ES", "YL", "LY", "9H", "A6", "A7", "9V", "9M"]

    /// Another country's tail typed without its dash, or nothing.
    static func undashedTail(_ compact: String) -> String? {
        guard match(#"^[A-Z0-9]{5}$"#, compact) != nil else { return nil }
        let one = String(compact.prefix(1)), two = String(compact.prefix(2))
        if undashedOne.contains(one), match(#"^.[A-Z]{4}$"#, compact) != nil { return compact }
        if undashedTwo.contains(two), match(#"^..[A-Z]{3}$"#, compact) != nil { return compact }
        return nil
    }

    /// What one reading is called when the field offers both: "Flight N1
    /// 2345", "Callsign ABC123", "Aircraft N12345", "Aircraft address ABC123".
    static func choice(_ q: Query) -> String {
        switch q {
        case let .number(code, number, airline): return "Flight " + (airline.map { "\($0) \(number)" } ?? "\(code) \(number)")
        case let .callsign(c): return "Callsign \(c)"
        case let .tail(t): return "Aircraft \(t)"
        case let .hex(h): return "Aircraft address \(h.uppercased())"
        default: return understood(q, name: { _ in nil })
        }
    }

    /// The flight number in a pasted text, and a date if one is there.
    /// The number is the airline's code, a space and the digits without
    /// leading zeros ("XX 123"). A known airline's code or name is taken
    /// before an unknown code, and the first of each kind before a later one.
    /// A gate, a seat or an aircraft type is not a number: a code right
    /// after "Gate", "Terminal", "Seat" and the like is skipped, and so is a
    /// letter-and-digit code run straight into digits ("C19", "A320") unless
    /// it is a known airline's. The date is the first after the number, else
    /// the first before it; a day without a year is the first such day from
    /// yesterday on. Nothing else from the text is kept.
    static func fromPaste(_ text: String, airlines: [AirlineRef], today: String, locale: Locale) -> (number: String, date: String?)? {
        let ns = text as NSString
        let known = Set(airlines.map { $0.iata.uppercased() })
        // Lower rank first: a known airline, then an unknown code, then a
        // known code run into its digits.
        var best: (rank: Int, at: Int, number: String)?
        func offer(_ rank: Int, _ at: Int, _ number: String) {
            if best == nil || (rank, at) < (best!.rank, best!.at) { best = (rank, at, number) }
        }
        let notANumber = try? NSRegularExpression(
            pattern: #"(?i)(?<![\p{L}])(gate|terminal|seat|boarding|zone|group|row|aircraft|equipment|plane)\s*[:#.]?\s*$"#)
        // A two-character airline code (in capitals, as tickets print it) and 1 to 4 digits.
        if let re = try? NSRegularExpression(pattern: #"(?<![A-Za-z0-9])([A-Z][A-Z0-9]|[0-9][A-Z])[ -]?0*([0-9]{1,4})(?![0-9A-Za-z:])"#) {
            for m in re.matches(in: text, range: NSRange(location: 0, length: ns.length)) {
                let code = ns.substring(with: m.range(at: 1))
                let before = ns.substring(to: m.range.location)
                if let notANumber,
                   notANumber.firstMatch(in: before, range: NSRange(location: 0, length: (before as NSString).length)) != nil { continue }
                let codeEnd = m.range(at: 1).location + m.range(at: 1).length
                let next = codeEnd < ns.length ? ns.character(at: codeEnd) : 0
                let runOn = code.contains(where: \.isNumber) && next >= 48 && next <= 57
                let isKnown = known.contains(code)
                if runOn && !isKnown { continue }
                offer(runOn ? 2 : isKnown ? 0 : 1, m.range.location, code + " " + ns.substring(with: m.range(at: 2)))
            }
        }
        // A known airline's name and digits.
        for a in airlines where !a.name.isEmpty {
            let pattern = #"(?i)(?<![\p{L}])"# + NSRegularExpression.escapedPattern(for: a.name) + #"\s*0*([0-9]{1,4})(?![0-9A-Za-z:])"#
            guard let re = try? NSRegularExpression(pattern: pattern, options: [.caseInsensitive]),
                  let m = re.firstMatch(in: text, range: NSRange(location: 0, length: ns.length)) else { continue }
            offer(0, m.range.location, a.iata.uppercased() + " " + ns.substring(with: m.range(at: 1)))
        }
        guard let found = best else { return nil }
        let digits = found.number.split(separator: " ")
        let number = digits.count == 2 ? "\(digits[0]) \(Int(digits[1]).map(String.init) ?? String(digits[1]))" : found.number
        return (number, pastedDate(text, after: found.at, today: today, locale: locale))
    }

    /// The line under the field. `name` gives an airport's city (or an
    /// airline's name) for a code.
    static func understood(_ q: Query, name: (String) -> String?) -> String {
        func place(_ c: String) -> String { name(c).map { "\($0) (\(c))" } ?? c }
        func city(_ codes: [String]) -> String { codes.first.flatMap(name) ?? codes.joined(separator: " or ") }
        switch q {
        case .empty: return ""
        case let .number(code, number, airline): return airline.map { "\($0) \(number)" } ?? "\(code) \(number)"
        case let .callsign(c): return "Callsign \(c)"
        case let .bare(n): return "Flight \(n) on which airline?"
        case let .route(from, to):
            if from.count > 1 { return "From which \(city(from)) airport?" }
            if to.count > 1 { return "To which \(city(to)) airport?" }
            guard let f = from.first, let t = to.first else { return hint }
            return "\(place(f)) to \(place(t))"
        case let .from(codes):
            if codes.count > 1 { return "From which \(city(codes)) airport?" }
            return codes.first.map { "From \(place($0)). Where to?" } ?? hint
        case let .to(codes):
            if codes.count > 1 { return "To which \(city(codes)) airport?" }
            return codes.first.map { "To \(place($0)). From where?" } ?? hint
        case let .airportOnly(codes):
            if codes.count > 1 { return "Leaving from or arriving at \(city(codes))?" }
            return "Leaving from or arriving at \(codes.first ?? "")?"
        case .tail, .hex: return choice(q)
        case let .either(flight, aircraft):
            let second = choice(aircraft)
            return choice(flight) + ", or " + second.prefix(1).lowercased() + second.dropFirst() + "?"
        case .unreadable: return hint
        }
    }

    // MARK: - Day chips (3.3)

    struct DayChip: Equatable {
        var date: String
        var label: String
        var spoken: String
    }

    /// Yesterday, Today, Tomorrow, then the next days by weekday and date:
    /// `count` chips in all. "Choose a day…" is the screen's own.
    static func dayChips(today: String, count: Int = 7) -> [DayChip] {
        guard let start = WatchRules.dayStart(today), count > 0 else { return [] }
        return (0..<count).map { i in
            let t = start + (i - 1) * 86_400
            let (wd, d, mo) = parts(t)
            let full = "\(weekdaysLong[wd]) \(d) \(monthsLong[mo - 1])"
            let date = dayString(t)
            switch i {
            case 0: return DayChip(date: date, label: "Yesterday", spoken: "Yesterday, " + full)
            case 1: return DayChip(date: date, label: "Today", spoken: "Today, " + full)
            case 2: return DayChip(date: date, label: "Tomorrow", spoken: "Tomorrow, " + full)
            default: return DayChip(date: date, label: "\(weekdays[wd]) \(d) \(months[mo - 1])", spoken: full)
            }
        }
    }

    /// A day further ahead than the lookups reach: nothing is asked for it.
    static func beyondReach(date: String, today: String, daysAhead: Int) -> Bool {
        guard let d = WatchRules.dayStart(date), let t = WatchRules.dayStart(today) else { return false }
        return (d - t) / 86_400 > daysAhead
    }

    // MARK: - The relay's answers, decoded (2.3)

    /// Who the times come from, as the relay says it.
    struct Source: Codable, Equatable {
        var id: String
        var name: String
        var url: String
        var credit: String
        /// The credit must be shown (a free plan).
        var required: Bool
        /// A notice that came with the data, passed on as it was.
        var notice: String?
    }

    /// One flight, one leg.
    struct Leg: Codable, Equatable {
        struct Airline: Codable, Equatable {
            var name: String?
            var iata: String?
            var icao: String?
        }

        /// One end of the leg, as the relay sends it.
        struct End: Codable, Equatable {
            var iata: String?
            var icao: String?
            var name: String?
            var city: String?
            var tz: String?
            /// Minutes from UTC, from the local time; for when `tz` is missing.
            var offset: Int?
            var sched: Int?
            var revised: Int?
            var terminal: String?
            var gate: String?
            /// Arrival only.
            var belt: String?
            var live: Bool?

            /// IATA, else ICAO.
            var code: String? { iata ?? icao }

            /// The end as a watch keeps it; nothing without a code.
            var end: Watch.Schedule.End? {
                guard let code else { return nil }
                return Watch.Schedule.End(code: code, city: city, tz: tz, offset: offset, sched: sched, revised: revised,
                                          terminal: terminal, gate: gate, belt: belt, live: live)
            }
        }

        /// The model only: the relay never passes the aircraft's address,
        /// so nothing from the lookup can pick an aircraft on the map.
        struct Aircraft: Codable, Equatable {
            var model: String?
        }

        /// "XX 123", as the airline sells it.
        var number: String?
        var callsign: String?
        var airline: Airline?
        /// operator | marketing | unknown
        var codeshare: String?
        /// The relay's word (docs/flight-lookups.md).
        var status: String
        var from: End
        var to: End
        var aircraft: Aircraft?
    }

    /// The stretch of time a departures board covered.
    struct Window: Codable, Equatable {
        var from: Int
        var to: Int
        var tz: String?
    }

    /// A 200 answer to find, days or route.
    struct Answer: Codable, Equatable {
        var source: Source?
        var ask: String
        /// When the relay got this copy from the flight service.
        var fetched: Int
        /// Always false now: the relay keeps no copy to serve.
        var stale: Bool
        var legs: [Leg]?
        var days: [String]?
        /// Route: early, late or rest.
        var part: String?
        var window: Window?
        var flights: [Leg]?
    }

    /// The answer to `status`.
    struct StatusAnswer: Codable, Equatable {
        var ask: String
        var enabled: Bool
        var route: Bool
        var nearOnly: Bool
        var daysAhead: Int
        var source: Source?

        enum CodingKeys: String, CodingKey {
            case ask, enabled, route, daysAhead, source
            case nearOnly = "near_only"
        }
    }

    /// A refusal: the relay's words, its reason, and when to ask again.
    struct Refusal: Codable, Equatable {
        var error: String
        /// bad_request, out_of_range, not_available, not_enabled, phone_day,
        /// unconfigured, near_only, quota, too_long or busy.
        var reason: String
        var daysAhead: Int?
        /// Unix time the day's share starts again.
        var resets: Int?
        /// The day lookups start again ("YYYY-MM-DD").
        var resumes: String?
    }

    /// What a watch keeps of a leg. `fetchedAt` is the answer's `fetched`;
    /// `told` is what the card showed when the flight was added. Neither the
    /// registration nor the aircraft's address is ever in a leg.
    static func schedule(from leg: Leg, answer: Answer, shown: Watch.Schedule.Told?) -> Watch.Schedule {
        return Watch.Schedule(fetchedAt: answer.fetched, number: leg.number, callsign: leg.callsign,
                              airline: leg.airline?.name, status: leg.status, codeshare: leg.codeshare,
                              from: leg.from.end ?? Watch.Schedule.End(code: ""),
                              to: leg.to.end ?? Watch.Schedule.End(code: ""),
                              model: leg.aircraft?.model, told: shown)
    }

    // MARK: - Several results (3.5)

    struct Grouped: Equatable {
        /// Legs that chain, in time order.
        var legs: [Leg]
        /// Left the day before the chosen day and land on it.
        var alsoLands: [Leg]
        var others: [Leg]
    }

    /// Two legs with the same number, origin and scheduled departure are
    /// one: the one with more filled values is kept (the first of two
    /// equally full). Sorted by scheduled departure, one without last.
    static func dedupe(_ legs: [Leg]) -> [Leg] {
        var out: [Leg] = []
        for l in legs {
            if let i = out.firstIndex(where: { $0.number == l.number && $0.from.code == l.from.code && $0.from.sched == l.from.sched }) {
                if filled(l) > filled(out[i]) { out[i] = l }
            } else {
                out.append(l)
            }
        }
        return out.enumerated().sorted { a, b in
            switch (a.element.from.sched, b.element.from.sched) {
            case let (x?, y?): return x != y ? x < y : a.offset < b.offset
            case (nil, nil): return a.offset < b.offset
            case (nil, _): return false
            case (_, nil): return true
            }
        }.map(\.element)
    }

    /// A leg's day is its departure's local day. The legs are the chain that
    /// starts with the earliest leg leaving on the chosen day: each next leg
    /// leaves from the last one's arrival airport within 24 h of the first
    /// departure. Also-lands left on another day and land on the chosen day.
    static func group(_ legs: [Leg], chosenDate: String) -> Grouped {
        let all = dedupe(legs)
        func depDay(_ l: Leg) -> String? { l.from.sched.map { localDay($0, tz: l.from.tz, offset: l.from.offset) } }
        func arrDay(_ l: Leg) -> String? { l.to.sched.map { localDay($0, tz: l.to.tz ?? l.from.tz, offset: l.to.offset ?? l.from.offset) } }
        var chain: [Int] = []
        if let first = all.indices.first(where: { depDay(all[$0]) == chosenDate }), let t0 = all[first].from.sched {
            chain = [first]
            while true {
                let last = all[chain.last!]
                guard let lastDep = last.from.sched, let arrives = last.to.code else { break }
                let next = all.indices.first { i in
                    guard !chain.contains(i), let dep = all[i].from.sched else { return false }
                    return all[i].from.code == arrives && dep > lastDep && dep - t0 <= 86_400
                }
                guard let n = next else { break }
                chain.append(n)
            }
        }
        var also: [Leg] = [], others: [Leg] = []
        for i in all.indices where !chain.contains(i) {
            let l = all[i]
            if depDay(l) != chosenDate, arrDay(l) == chosenDate { also.append(l) } else { others.append(l) }
        }
        return Grouped(legs: chain.map { all[$0] }, alsoLands: also, others: others)
    }

    // MARK: - Words (3.4, 3.9)

    enum Words {
        /// "Boarding · Delayed 16 min", and its SF Symbol. One order: a final
        /// state; else the phase; then the time difference, the departure's
        /// before take-off and the arrival's after.
        static func status(_ s: Watch.Schedule, now: Int) -> (words: String, symbol: String) {
            switch s.status {
            case "cancelled": return ("Cancelled", "xmark.circle")
            case "diverted": return ("Diverted", "arrow.triangle.branch")
            case "maybe_cancelled": return ("May be cancelled", "questionmark.circle")
            case "arrived":
                return (joined("Landed", difference(arrDelayMin(s), live: s.to.live == true, late: "%d min late", early: "%d min early")),
                        "airplane.arrival")
            default: break
            }
            let phase: (String, String)?
            switch s.status {
            case "check_in": phase = ("Check-in open", "person.badge.clock")
            case "boarding": phase = ("Boarding", "figure.walk")
            case "gate_closed": phase = ("Gate closed", "door.left.hand.closed")
            case "departed", "en_route": phase = ("In the air", "airplane")
            case "approaching": phase = ("Landing soon", "airplane.arrival")
            default: phase = nil
            }
            let flying = ["departed", "en_route", "approaching"].contains(s.status)
            var diff: String?
            if flying {
                diff = difference(arrDelayMin(s), live: s.to.live == true, late: "Landing %d min late", early: "Landing %d min early")
            } else {
                diff = difference(depDelayMin(s), live: s.from.live == true, late: "Delayed %d min", early: "%d min early")
                if diff == nil, s.status == "delayed" { diff = "Delayed" }
            }
            if let phase { return (joined(phase.0, diff), phase.1) }
            return (diff ?? "Scheduled", "clock")
        }

        /// Minutes late leaving (negative: early); nothing without both times.
        static func depDelayMin(_ s: Watch.Schedule) -> Int? {
            minutes(s.from.revised, s.from.sched)
        }

        /// Minutes late landing (negative: early); nothing without both times.
        static func arrDelayMin(_ s: Watch.Schedule) -> Int? {
            minutes(s.to.revised, s.to.sched)
        }

        /// "9:31 am" in the end's own time.
        static func time(_ t: Int, end: Watch.Schedule.End) -> String {
            clock(t, zone(end))
        }

        /// Days after (or before) the departure's local day: the "+1".
        static func dayShift(_ t: Int, from: Int, end: Watch.Schedule.End, start: Watch.Schedule.End) -> Int {
            (localDayNumber(t, zone(end)) - localDayNumber(from, zone(start)))
        }

        /// "2:31 pm your time" when the phone's zone differs, with the weekday when the day does.
        static func yourTime(_ t: Int, end: Watch.Schedule.End, phone: TimeZone) -> String? {
            let at = Date(timeIntervalSince1970: TimeInterval(t))
            let there = zone(end)
            guard there.secondsFromGMT(for: at) != phone.secondsFromGMT(for: at) else { return nil }
            let words = clock(t, phone) + " your time"
            guard localDayNumber(t, there) != localDayNumber(t, phone) else { return words }
            return weekdays[weekday(localDayNumber(t, phone))] + " " + words
        }

        /// The list row's day: nothing today, "Tomorrow", else "Sat 10 Jan".
        static func rowDay(_ t: Int, end: Watch.Schedule.End, now: Int) -> String? {
            let z = zone(end)
            let day = localDayNumber(t, z), today = localDayNumber(now, z)
            if day == today { return nil }
            if day == today + 1 { return "Tomorrow" }
            let (wd, d, mo) = parts(day * 86_400)
            return "\(weekdays[wd]) \(d) \(months[mo - 1])"
        }

        /// The end's zone: its IANA name, else its offset, else UTC.
        static func zone(_ e: Watch.Schedule.End) -> TimeZone {
            FlightSearch.zone(tz: e.tz, offset: e.offset)
        }

        private static func minutes(_ revised: Int?, _ sched: Int?) -> Int? {
            guard let r = revised, let s = sched else { return nil }
            return Int((Double(r - s) / 60).rounded())
        }

        private static func difference(_ d: Int?, live: Bool, late: String, early: String) -> String? {
            guard let d else { return nil }
            if d >= 5 { return late.replacingOccurrences(of: "%d", with: String(d)) }
            if d <= -5 { return early.replacingOccurrences(of: "%d", with: String(-d)) }
            return live ? "On time" : nil
        }

        private static func joined(_ a: String, _ b: String?) -> String {
            b.map { "\(a) · \($0)" } ?? a
        }

        private static func clock(_ t: Int, _ z: TimeZone) -> String {
            let local = t + z.secondsFromGMT(for: Date(timeIntervalSince1970: TimeInterval(t)))
            let secs = ((local % 86_400) + 86_400) % 86_400
            let h = secs / 3600, m = (secs % 3600) / 60
            let h12 = h % 12 == 0 ? 12 : h % 12
            return "\(h12):" + (m < 10 ? "0" : "") + "\(m) " + (h < 12 ? "am" : "pm")
        }
    }

    // MARK: - When to ask again (docs/flight-lookups.md, "How often")

    /// How long an answer stays fresh, seconds; nothing when it is final.
    /// The relay keeps no copy, so every ask is a new call on the free plan:
    /// the table keeps one flight to about a dozen calls in all and fewer
    /// than ten on its busiest UTC day. The final rows are read first, then
    /// the arrival's, then the departure's; each boundary belongs to the
    /// row below it. For an empty answer `dep` is 00:00 UTC of the day asked
    /// for. In the air it is asked for soon after takeoff, half way on a long
    /// flight, and from 40 minutes before landing: the radar and the network
    /// follow the flight meanwhile.
    static func freshFor(dep: Int?, arr: Int?, status: String, empty: Bool, now: Int) -> Int? {
        let h = 3600, m = 60
        if empty {
            if let dep, dep - now > 2 * 86_400 { return 24 * h }
            return 6 * h
        }
        if status == "arrived" || status == "cancelled" { return nil }
        if let arr, now >= arr + 20 * m { return nil }
        if let arr, now >= arr - 40 * m { return 30 * m }
        guard let dep else { return 6 * h }
        // Once it is up the airline has a new landing time, from the plan it
        // is flying: asked for 35 min after it left the gate, and on a long
        // flight once more half way.
        let up = dep + 35 * m - now
        if now >= dep + 20 * m {
            guard let arr else { return up >= 10 * m ? up : 60 * m }
            if up >= 10 * m { return up }
            let half = dep + (arr - dep) / 2 - now
            if arr - dep >= 4 * h, half >= 30 * m { return half }
            return max(arr - 40 * m - now, 30 * m)
        }
        if now >= dep - 25 * m { return max(15 * m, min(up, 1 * h)) }
        let x = dep - now
        if x > 72 * h { return x - 72 * h }
        if x > 24 * h { return 24 * h }
        if x > 6 * h { return 6 * h }
        if x > 2 * h { return 2 * h }
        return 1 * h
    }

    /// A flight with no copy of its times is first asked about this long
    /// before 00:00 UTC of its date, at the soonest.
    static let firstAskBeforeS = 72 * 3600

    /// For "Next check about ...": when the watch's times are next asked
    /// for, by the freshness table at the time of its copy. The relay keeps
    /// no copy, so every ask is a new call: this table keeps them few. Nothing when the
    /// times are final or there is nothing to look up yet.
    static func nextCheck(_ w: Watch, now: Int) -> Int? {
        guard w.target.kind == .flight else { return nil }
        let day = w.target.date.flatMap(WatchRules.dayStart)
        if let s = w.schedule {
            return freshFor(dep: s.departs, arr: s.arrives, status: s.status, empty: false, now: s.fetchedAt)
                .map { s.fetchedAt + $0 }
        }
        guard let l = w.lookup else { return day.map { max(now, $0 - firstAskBeforeS) } ?? now }
        if l.result == "far" { return nil }
        return freshFor(dep: day, arr: nil, status: "unknown", empty: true, now: l.at).map { l.at + $0 }
    }

    /// Whether a watch's times should be asked again now. The count of
    /// refreshes in 24 hours (`refreshesADay`) is the tracker's to keep.
    /// With no copy (none yet, or the old one deleted at six days) a flight
    /// is asked about only from three days before its date.
    static func refreshDue(_ w: Watch, now: Int, daysAhead: Int) -> Bool {
        guard w.target.kind == .flight, let number = w.target.number, !number.isEmpty,
              let date = w.target.date, let day = WatchRules.dayStart(date),
              !WatchRules.isExpired(w, now: now), w.matched?.state != .landed, w.matched?.over != true else { return false }
        if w.schedule == nil, w.lookup == nil || w.lookup?.result == "far" {
            return now >= day - firstAskBeforeS && !beyondReach(date: date, today: dayString(now), daysAhead: daysAhead)
        }
        guard let next = nextCheck(w, now: now) else { return false }
        // nothing new can come once the copy's times say it is over
        if let s = w.schedule, freshFor(dep: s.departs, arr: s.arrives, status: s.status, empty: false, now: now) == nil { return false }
        return now >= next
    }

    /// A ceiling on the phone: refreshes of one watch in 24 hours.
    static let refreshesADay = 12

    // MARK: - What is told (4.3)

    enum Change: Equatable {
        case delayed(Int)
        case landsLate(Int)
        case gateChange(from: String, to: String)
        case cancelled
    }

    /// A delay is told at this many minutes or more, and this many more than told before.
    static let delayStepMin = 15

    /// What the new times change, in the order cancelled (alone), delayed,
    /// lands late, gate change. Each is told once per value (`told`), so
    /// what the card showed when the flight was added is never told.
    /// `alerts` nil is on for "I'm on it" and "I'm meeting it", off for
    /// "Just following". `airborne` is the watch's own state from ADS-B.
    static func changes(old: Watch.Schedule?, new: Watch.Schedule, role: Watch.Role?, alerts: Bool?, airborne: Bool) -> [Change] {
        guard alerts ?? (role == .onIt || role == .meeting) else { return [] }
        let told = new.told ?? old?.told ?? Watch.Schedule.Told()
        if new.status == "cancelled" {
            return told.cancelled == true ? [] : [.cancelled]
        }
        let flying = airborne || ["departed", "en_route", "approaching", "arrived", "diverted"].contains(new.status)
        var out: [Change] = []
        if role != .meeting, !flying, let d = Words.depDelayMin(new),
           d >= delayStepMin, d >= (told.delayMin ?? 0) + delayStepMin {
            out.append(.delayed(d))
        }
        if role == .meeting, new.status != "arrived", new.status != "diverted", let d = Words.arrDelayMin(new),
           d >= delayStepMin, d >= (told.arrDelayMin ?? 0) + delayStepMin {
            out.append(.landsLate(d))
        }
        if !flying, let was = told.gate, !was.isEmpty, let now = new.from.gate, !now.isEmpty, now != was {
            out.append(.gateChange(from: was, to: now))
        }
        return out
    }

    /// The schedule with what was just told remembered, and the first gate
    /// known (which is not a change).
    static func told(_ s: Watch.Schedule, after: [Change]) -> Watch.Schedule {
        var t = s.told ?? Watch.Schedule.Told()
        for c in after {
            switch c {
            case let .delayed(n): t.delayMin = n
            case let .landsLate(n): t.arrDelayMin = n
            case let .gateChange(_, to): t.gate = to
            case .cancelled: t.cancelled = true
            }
        }
        if t.gate == nil || t.gate == "", let g = s.from.gate, !g.isEmpty { t.gate = g }
        var out = s
        out.told = (s.told == nil && t == Watch.Schedule.Told()) ? nil : t
        return out
    }

    // MARK: - Keeping the phone's copy (4.4)

    /// How long anything from AeroDataBox is kept on the phone, from the
    /// relay's fetch: six days, for every role. There is no "own record"
    /// exception: "I'm on it" and "I'm meeting it" go at six days too. A
    /// refresh brings a new copy with a new fetch time.
    static let keepS = 6 * 86_400

    /// Whether the watch may keep its schedule now.
    static func keepSchedule(_ w: Watch, now: Int) -> Bool {
        guard let s = w.schedule else { return true }
        return now <= s.fetchedAt + keepS
    }

    /// Whether the watch may keep the result of its last lookup ("nothing
    /// that day", "too far ahead") now: six days from when it came.
    static func keepLookup(_ w: Watch, now: Int) -> Bool {
        guard let l = w.lookup else { return true }
        return now <= l.at + keepS
    }

    // MARK: - Days and zones (no clock: every time is passed in)

    static let weekdays = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"]
    static let weekdaysLong = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"]
    static let months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
    static let monthsLong = ["January", "February", "March", "April", "May", "June", "July", "August", "September",
                             "October", "November", "December"]

    /// An IANA name, else minutes from UTC, else UTC.
    static func zone(tz: String?, offset: Int?) -> TimeZone {
        if let tz, let z = TimeZone(identifier: tz) { return z }
        if let offset, let z = TimeZone(secondsFromGMT: offset * 60) { return z }
        return TimeZone(secondsFromGMT: 0)!
    }

    /// "YYYY-MM-DD" of a time in UTC.
    static func dayString(_ t: Int) -> String {
        let (y, m, d) = civil(floorDiv(t, 86_400))
        return String(format: "%04d-%02d-%02d", y, m, d)
    }

    /// "YYYY-MM-DD" of a time at a place.
    static func localDay(_ t: Int, tz: String?, offset: Int?) -> String {
        dayString(localDayNumber(t, zone(tz: tz, offset: offset)) * 86_400)
    }

    /// Days since 1970-01-01 of a time's local day in a zone.
    static func localDayNumber(_ t: Int, _ z: TimeZone) -> Int {
        floorDiv(t + z.secondsFromGMT(for: Date(timeIntervalSince1970: TimeInterval(t))), 86_400)
    }

    // ---- helpers -----------------------------------------------------------------

    private static func floorDiv(_ a: Int, _ b: Int) -> Int {
        a >= 0 ? a / b : -((-a + b - 1) / b)
    }

    /// 0 is Sunday. 1970-01-01 was a Thursday.
    private static func weekday(_ dayNumber: Int) -> Int {
        ((dayNumber + 4) % 7 + 7) % 7
    }

    /// Weekday, day of the month and month of a UTC midnight.
    private static func parts(_ t: Int) -> (Int, Int, Int) {
        let n = floorDiv(t, 86_400)
        let (_, m, d) = civil(n)
        return (weekday(n), d, m)
    }

    /// The civil date of a day count (proleptic Gregorian).
    private static func civil(_ days: Int) -> (Int, Int, Int) {
        let z = days + 719_468
        let era = (z >= 0 ? z : z - 146_096) / 146_097
        let doe = z - era * 146_097
        let yoe = (doe - doe / 1460 + doe / 36_524 - doe / 146_096) / 365
        let doy = doe - (365 * yoe + yoe / 4 - yoe / 100)
        let mp = (5 * doy + 2) / 153
        let d = doy - (153 * mp + 2) / 5 + 1
        let m = mp < 10 ? mp + 3 : mp - 9
        return (yoe + era * 400 + (m <= 2 ? 1 : 0), m, d)
    }

    private static func match(_ pattern: String, _ s: String) -> [String]? {
        guard let re = try? NSRegularExpression(pattern: pattern) else { return nil }
        let ns = s as NSString
        guard let m = re.firstMatch(in: s, range: NSRange(location: 0, length: ns.length)) else { return nil }
        return (0..<m.numberOfRanges).map { i in
            let r = m.range(at: i)
            return r.location == NSNotFound ? "" : ns.substring(with: r)
        }
    }

    private static func fold(_ s: String) -> String {
        s.folding(options: [.caseInsensitive, .diacriticInsensitive], locale: Locale(identifier: "en_US_POSIX"))
            .split(whereSeparator: { $0.isWhitespace }).joined(separator: " ")
    }

    private static func firstWord(_ s: String) -> String {
        String(s.split(whereSeparator: { $0.isWhitespace }).first ?? "")
    }

    /// Filled values in a leg, counted as the relay counts them.
    private static func filled(_ l: Leg) -> Int {
        func end(_ e: Leg.End) -> Int {
            let values: [Any?] = [e.iata, e.icao, e.name, e.city, e.tz, e.offset, e.sched, e.revised,
                                  e.terminal, e.gate, e.belt, e.live]
            return values.compactMap { $0 }.count
        }
        let airline = [l.airline?.name, l.airline?.iata, l.airline?.icao].compactMap { $0 }.count
        let aircraft = [l.aircraft?.model].compactMap { $0 }.count
        let top: [Any?] = [l.number, l.callsign, l.codeshare, l.status]
        return top.compactMap { $0 }.count + airline + aircraft + end(l.from) + end(l.to)
    }

    /// The first date after `after` in a pasted text, else the first before
    /// it (a booking date often comes before the flight): 2026-01-10,
    /// 10 Jan [2026], Jan 10 [2026], or 1/10 in the locale's order of day and month.
    private static func pastedDate(_ text: String, after: Int, today: String, locale: Locale) -> String? {
        let ns = text as NSString
        let all = NSRange(location: 0, length: ns.length)
        let month = #"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?"#
        var found: [(at: Int, y: Int?, m: Int, d: Int)] = []
        func each(_ pattern: String, _ make: (NSTextCheckingResult) -> (Int?, Int, Int)?) {
            guard let re = try? NSRegularExpression(pattern: pattern, options: [.caseInsensitive]) else { return }
            for m in re.matches(in: text, range: all) {
                if let (y, mo, d) = make(m) { found.append((m.range.location, y, mo, d)) }
            }
        }
        func group(_ m: NSTextCheckingResult, _ i: Int) -> String? {
            let r = m.range(at: i)
            return r.location == NSNotFound ? nil : ns.substring(with: r)
        }
        func monthNumber(_ s: String?) -> Int? {
            guard let s else { return nil }
            return months.firstIndex { s.lowercased().hasPrefix($0.lowercased()) }.map { $0 + 1 }
        }
        each(#"(?<![0-9])([0-9]{4})-([0-9]{2})-([0-9]{2})(?![0-9])"#) { m in
            guard let y = Int(group(m, 1) ?? ""), let mo = Int(group(m, 2) ?? ""), let d = Int(group(m, 3) ?? "") else { return nil }
            return (y, mo, d)
        }
        each(#"(?<![0-9])([0-9]{1,2})(?:st|nd|rd|th)?\s+"# + month + #"(?:,?\s+([0-9]{4}))?(?![0-9a-z])"#) { m in
            guard let d = Int(group(m, 1) ?? ""), let mo = monthNumber(group(m, 2)) else { return nil }
            return (group(m, 3).flatMap { Int($0) }, mo, d)
        }
        each(#"(?<![a-z])"# + month + #"\s+([0-9]{1,2})(?:st|nd|rd|th)?(?:,?\s+([0-9]{4}))?(?![0-9:])"#) { m in
            guard let mo = monthNumber(group(m, 1)), let d = Int(group(m, 2) ?? "") else { return nil }
            return (group(m, 3).flatMap { Int($0) }, mo, d)
        }
        let format = DateFormatter.dateFormat(fromTemplate: "Md", options: 0, locale: locale) ?? "M/d"
        let monthFirst = (format.firstIndex(of: "M") ?? format.startIndex) < (format.firstIndex(of: "d") ?? format.endIndex)
        each(#"(?<![0-9/])([0-9]{1,2})/([0-9]{1,2})(?:/([0-9]{2}|[0-9]{4}))?(?![0-9/])"#) { m in
            guard let a = Int(group(m, 1) ?? ""), let b = Int(group(m, 2) ?? "") else { return nil }
            let y = group(m, 3).flatMap { Int($0) }.map { $0 < 100 ? 2000 + $0 : $0 }
            return monthFirst ? (y, a, b) : (y, b, a)
        }
        guard let start = WatchRules.dayStart(today) else { return nil }
        let thisYear = Int(today.prefix(4)) ?? 1970
        for f in found.sorted(by: { ($0.at < after ? 1 : 0, $0.at) < ($1.at < after ? 1 : 0, $1.at) }) {
            if let y = f.y {
                let s = String(format: "%04d-%02d-%02d", y, f.m, f.d)
                if WatchRules.dayStart(s) != nil { return s }
                continue
            }
            for y in [thisYear, thisYear + 1] {
                let s = String(format: "%04d-%02d-%02d", y, f.m, f.d)
                if let t = WatchRules.dayStart(s), t >= start - 86_400 { return s }
            }
        }
        return nil
    }
}
