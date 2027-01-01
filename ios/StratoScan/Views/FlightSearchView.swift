import SwiftUI

// "Add a flight" when flight times can be looked up (docs/flight-lookups.md):
// one search field, day chips, and result cards with the airline's times.
// The list opens it in place of the choices of SearchView.swift only when
// `viewModel.flightClient.available`, decided when "Add a flight" is
// tapped. "Add without checking" at its foot always opens the form.
//
// A search is made only on "Search" (the return key or the button), a day
// chip, an airline or airport chip, or the Search under a paste: never for
// each character, and never on a pause. What is typed is never saved.

// ---- what the screen says, worked out from plain values ------------------------

/// The words and sums of the search screen: no screen, no list, no clock and
/// no network, so a test can run them.
enum FlightScreens {
    /// What to offer under a line that says why nothing came back.
    enum Step: Equatable {
        case withoutChecking, tryAgain, byRoute, searchNumber
    }

    /// A line and its next steps (the design's 3.7).
    struct Said: Equatable {
        var line: String
        var steps: [Step]
    }

    static let placeholder = "Flight number or route"
    static let examples = "Try XX 123, Example Air 123, or RDU to QQA"
    static let withoutChecking = "Add without checking"
    static let searching = "Searching"
    static let slow = "Asking the flight service\u{2026}"
    static let noAnswer = "The flight service didn't answer."
    static let notEnabled = "Flight times aren't available for this phone."
    static let notAvailable = "That flight can't be looked up."
    static let badRequest = "The flight service didn't understand that."
    static let tooLong = "That airport's list is too long to read. Search by flight number."
    static let routePaused = "Route search is paused for now. Search by flight number."
    static let nearOnly = "Flight lookups are limited to today and tomorrow for now."
    static let paused = "Flight lookups are paused for now."
    static let oneAtATime = "StratoScan follows one flight at a time. For a trip with a change, add each flight."
    static let searchTheNumber = "Looking for a number someone sent you? Search the number."
    static let already = "Already in your flights"
    /// The button on a result, and the line over its choices.
    static let add = "Add flight"
    static let addAs = "Add this flight as"
    static let changeAndAdd = "Change alerts and add a note"
    static let probablyYours = "Probably yours"
    static let noPaste = "No flight number found in what was pasted."

    /// The day lookups do not reach yet: nothing is asked.
    static func farAhead(_ days: Int) -> String {
        "Times for flights this far ahead aren't available yet. Add it now and StratoScan will look it up when it's within \(days) days."
    }

    static func notOnDay(_ number: String, _ day: String) -> String {
        "\(number) doesn't fly on \(dayWords(day)), or isn't in the schedule yet."
    }

    static func noneNear(_ number: String) -> String {
        "No flight \(number) found near that day. Airlines sometimes change numbers."
    }

    static func callsignNone(_ callsign: String, _ day: String) -> String {
        "No flight found for \(callsign) on \(dayWords(day)). A callsign isn't always the flight number."
    }

    /// "It flies Fri 9 and Sun 11."
    static func flies(_ days: [String]) -> String {
        let said = days.map(shortDay)
        guard let last = said.last else { return "" }
        let list = said.count == 1 ? last : said.dropLast().joined(separator: ", ") + " and " + last
        return "It flies \(list)."
    }

    static func found(_ n: Int) -> String { n == 1 ? "1 flight found" : "\(n) flights found" }

    static func legs(_ n: Int) -> String { "This number flies \(n) legs that day" }

    /// "Also lands on Sat 10 Jan (left Fri 9)".
    static func alsoLands(_ day: String, left: String?) -> String {
        "Also lands on \(dayWords(day))" + (left.map { " (left \(shortDay($0)))" } ?? "")
    }

    static func pasted(_ number: String, _ day: String?) -> String {
        "Found \(number)" + (day.map { ", " + dayWords($0) } ?? "")
    }

    static func soldAs(_ number: String) -> String { "Probably \(number) (sold as)" }

    // ---- an aircraft by its tail number or address (#219) ----

    /// Not in the air, not seen, or not to be shown: one answer for all
    /// three, so a search never says that a hidden aircraft exists.
    static func notSeen(_ name: String) -> String { "\(name) isn't being seen right now." }
    static func keepAnEye(_ name: String) -> String { "Alert me when \(name) is near" }
    static let netUnavailable = "The network can't be asked just now. Try again shortly."
    static let networkOff = "Finding an aircraft uses the public network, which is switched off in Settings."
    static let findAircraft = "Find an aircraft"
    static let watchNear = "StratoScan will alert you when it's near your radar, while StratoScan is open."
    static let watchNoRadar = "Added to your list. Only a radar can say when it is near, so there are no alerts for it without one."

    /// "3,000 ft", "On the ground", nothing when unknown.
    static func altitude(feet: Double?, ground: Bool) -> String? {
        if ground { return "On the ground" }
        guard let feet else { return nil }
        let n = NumberFormatter()
        n.numberStyle = .decimal
        n.locale = Locale(identifier: "en_US")
        return (n.string(from: NSNumber(value: Int((feet / 100).rounded() * 100))) ?? "\(Int(feet))") + " ft"
    }

    /// "120 nm from you", "1 nm from your radar".
    static func away(_ nm: Double, from whom: String) -> String {
        "\(max(1, Int(nm.rounded()))) nm from \(whom)"
    }

    /// "Seen 3 min ago", only for a copy more than a minute old.
    static func age(_ seconds: Int) -> String? {
        guard seconds > 60 else { return nil }
        let min = seconds / 60
        return min < 60 ? "Seen \(min) min ago" : "Seen over an hour ago"
    }

    /// The found aircraft's row: its title (the registration, else the
    /// name it was searched by) and the lines under it, in order: the type
    /// and callsign, the altitude, the distances, the age of the copy.
    static func foundRow(registration: String?, searched: String, type: String?, callsign: String?, altitude: String?,
                         fromYouNm: Double?, fromRadarNm: Double?, ageS: Int) -> (title: String, lines: [String]) {
        let title = registration.flatMap { $0.isEmpty ? nil : $0 } ?? searched
        var lines: [String] = []
        let what = [type, callsign.map { "Callsign \($0)" }].compactMap { $0 }.filter { !$0.isEmpty }
        if !what.isEmpty { lines.append(what.joined(separator: " · ")) }
        if let altitude { lines.append(altitude) }
        let away = [fromYouNm.map { Self.away($0, from: "you") }, fromRadarNm.map { Self.away($0, from: "your radar") }].compactMap { $0 }
        if !away.isEmpty { lines.append(away.joined(separator: " · ")) }
        if let a = age(ageS) { lines.append(a) }
        return (title, lines)
    }

    /// The refusal's line and what to offer (the design's 3.7). `resetsAt`
    /// is the phone's clock time the day's share starts again.
    static func refused(reason: String, words: String, resetsAt: String?, resumes: String?, route: Bool,
                        daysAhead: Int?) -> Said {
        let again = resumes.map { " They start again on \(dayWords($0))." } ?? ""
        switch reason {
        case "bad_request": return Said(line: words.isEmpty ? badRequest : words, steps: [.withoutChecking])
        case "out_of_range": return Said(line: farAhead(daysAhead ?? 180), steps: [.withoutChecking])
        case "not_available": return Said(line: notAvailable, steps: [.withoutChecking])
        case "not_enabled": return Said(line: notEnabled, steps: [.withoutChecking])
        case "too_long": return Said(line: tooLong, steps: [.searchNumber, .withoutChecking])
        case "near_only": return Said(line: nearOnly + again, steps: [.withoutChecking])
        case "quota":
            // the route search's own stop leaves number search on
            if route && resumes == nil { return Said(line: routePaused, steps: [.searchNumber, .withoutChecking]) }
            return Said(line: paused + again, steps: [.withoutChecking])
        case "phone_day":
            let more = resetsAt.map { " You can look up more after \($0)." } ?? ""
            return Said(line: (words.isEmpty ? "You've looked up a lot of flights today." : words) + more, steps: [.withoutChecking])
        default:
            return Said(line: noAnswer, steps: [.tryAgain, .withoutChecking])
        }
    }

    /// "No nonstop flights from RDU to QQA between 7:00 pm and 7:00 am."
    static func noFlights(_ from: String, _ to: String, between: (String, String)?) -> String {
        "No nonstop flights from \(from) to \(to)" + (between.map { " between \($0.0) and \($0.1)" } ?? "") + "."
    }

    static func window(_ from: String, _ to: String) -> String { "Departures from \(from) to \(to)" }
    static func allDay(_ day: String) -> String { "Departures all day \(dayWords(day))" }

    // ---- a result ----

    /// "Example Air 123": the airline's name and the number, else the number as sold.
    static func title(_ leg: FlightSearch.Leg) -> String {
        if let name = leg.airline?.name, !name.isEmpty, let parts = leg.number?.split(separator: " "), parts.count == 2 {
            return name + " " + parts[1]
        }
        return leg.number ?? leg.callsign ?? "Flight"
    }

    /// The codeshare line: "Sold by Example Air as XX 123. Flown by Other
    /// Air as XXX123." `operatorName` names a callsign's three letters.
    static func codeshare(_ leg: FlightSearch.Leg, operatorName: (String) -> String?) -> String? {
        guard leg.codeshare == "marketing" else { return nil }
        let seller = leg.airline?.name ?? leg.number ?? "the airline"
        let sold = "Sold by \(seller)" + (leg.number.map { " as \($0)" } ?? "") + "."
        guard let cs = leg.callsign, cs.count > 3 else { return sold + " The callsign may differ." }
        let flyer = operatorName(String(cs.prefix(3))) ?? cs
        return sold + " Flown by \(flyer) as \(cs)."
    }

    /// The planned aircraft's model. The lookup never says which aircraft
    /// it is, and StratoScan never looks for one by it.
    static func aircraft(_ leg: FlightSearch.Leg) -> String? {
        leg.aircraft?.model.flatMap { $0.isEmpty ? nil : $0 }
    }

    /// An end without live updates: said once on the card.
    static func notLive(_ leg: FlightSearch.Leg) -> Bool { leg.from.live != true || leg.to.live != true }

    /// The card as one sentence, for VoiceOver: "Example Air 123, Exampleton
    /// to Raleigh, Saturday 10 January, boarding, delayed 16 min, leaves
    /// 8:21 am Exampleton time, was 8:05 am, arrives 9:31 am Raleigh time,
    /// gate C19, Example 320."
    static func spoken(_ leg: FlightSearch.Leg, status: String, city: (FlightSearch.Leg.End) -> String) -> String {
        var parts = [title(leg), "\(city(leg.from)) to \(city(leg.to))"]
        if let day = departureDay(leg) { parts.append(spokenDay(day)) }
        if !status.isEmpty { parts.append(status.replacingOccurrences(of: " · ", with: ", ").lowercased()) }
        func at(_ e: FlightSearch.Leg.End, _ verb: String) {
            guard let w = e.end, let t = w.revised ?? w.sched else { return }
            var said = "\(verb) \(FlightSearch.Words.time(t, end: w)) \(city(e)) time"
            if let s = w.sched, w.revised != nil, w.revised != s { said += ", was \(FlightSearch.Words.time(s, end: w))" }
            parts.append(said)
        }
        at(leg.from, "leaves")
        at(leg.to, "arrives")
        if let g = leg.from.gate, !g.isEmpty { parts.append("gate \(g)") }
        if let m = leg.aircraft?.model, !m.isEmpty { parts.append(m) }
        return parts.joined(separator: ", ") + "."
    }

    // ---- days ----

    static func zone(_ e: FlightSearch.Leg.End) -> TimeZone {
        if let tz = e.tz, let z = TimeZone(identifier: tz) { return z }
        if let o = e.offset, let z = TimeZone(secondsFromGMT: o * 60) { return z }
        return TimeZone(identifier: "UTC") ?? .current
    }

    /// "YYYY-MM-DD" of a time in a zone.
    static func localDay(_ t: Int, zone: TimeZone) -> String {
        var cal = Calendar(identifier: .gregorian)
        cal.timeZone = zone
        let c = cal.dateComponents([.year, .month, .day], from: Date(timeIntervalSince1970: TimeInterval(t)))
        return String(format: "%04d-%02d-%02d", c.year ?? 0, c.month ?? 0, c.day ?? 0)
    }

    /// The day it leaves, at the airport it leaves from: the day a watch keeps.
    static func departureDay(_ leg: FlightSearch.Leg) -> String? {
        guard let t = leg.from.sched ?? leg.from.revised else { return nil }
        return localDay(t, zone: zone(leg.from))
    }

    static func arrivalDay(_ leg: FlightSearch.Leg) -> String? {
        guard let t = leg.to.sched ?? leg.to.revised else { return nil }
        return localDay(t, zone: zone(leg.to))
    }

    private static func parts(_ date: String) -> (weekday: Int, day: Int, month: Int)? {
        let f = date.split(separator: "-").compactMap { Int($0) }
        guard f.count == 3 else { return nil }
        var utc = Calendar(identifier: .gregorian)
        utc.timeZone = TimeZone(identifier: "UTC") ?? .current
        guard let d = utc.date(from: DateComponents(year: f[0], month: f[1], day: f[2], hour: 12)) else { return nil }
        let c = utc.dateComponents([.weekday, .day, .month], from: d)
        guard let wd = c.weekday, let dd = c.day, let mm = c.month else { return nil }
        return (wd - 1, dd, mm - 1)
    }

    private static let weekdays = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"]
    private static let weekdaysLong = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"]
    private static let months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
    private static let monthsLong = ["January", "February", "March", "April", "May", "June", "July", "August",
                                     "September", "October", "November", "December"]

    /// "Sat 10 Jan".
    static func dayWords(_ date: String) -> String {
        guard let p = parts(date) else { return date }
        return "\(weekdays[p.weekday]) \(p.day) \(months[p.month])"
    }

    /// "Fri 9".
    static func shortDay(_ date: String) -> String {
        guard let p = parts(date) else { return date }
        return "\(weekdays[p.weekday]) \(p.day)"
    }

    /// "Saturday 10 January".
    static func spokenDay(_ date: String) -> String {
        guard let p = parts(date) else { return date }
        return "\(weekdaysLong[p.weekday]) \(p.day) \(monthsLong[p.month])"
    }

    // ---- already in the list ----

    /// A number or callsign without spaces or dashes, in capitals.
    static func clean(_ s: String) -> String { s.uppercased().filter { !$0.isWhitespace && $0 != "-" } }

    /// The watch that already is this result: the same number, the leg's
    /// departure day for a watch whose day is the day it leaves (its arrival
    /// day for one whose day is the day it arrives), and, when the watch has
    /// an origin, the same origin. One added at the radar doesn't count: it
    /// has no airline times, and gives way to the person's own.
    static func already(_ leg: FlightSearch.Leg, in watches: [Watch]) -> Watch? {
        let byNumber = leg.number != nil
        guard let number = (leg.number ?? leg.callsign).map(clean), !number.isEmpty else { return nil }
        let dep = departureDay(leg), arr = arrivalDay(leg)
        return watches.first { w in
            let theirs = clean((byNumber ? w.target.number : w.target.callsign) ?? "")
            guard w.target.kind == .flight, w.fromRadar == nil, let date = w.target.date, theirs == number else { return false }
            let day = (w.target.dateIs ?? .departure) == .arrival ? arr : dep
            guard date == day else { return false }
            guard let origin = w.matched?.origin, !origin.isEmpty else { return true }
            return origin == leg.from.iata || origin == leg.from.icao
        }
    }

    /// "Both legs" is offered only when neither leg is in the list yet: a
    /// leg already there would be added twice. A new leg alone is added
    /// from its own card.
    static func bothNew(_ legs: [FlightSearch.Leg], in watches: [Watch]) -> Bool {
        legs.count == 2 && legs.allSatisfy { already($0, in: watches) == nil }
    }

    /// Results with the same number, origin and departure are one flight.
    static func key(_ leg: FlightSearch.Leg) -> String {
        [clean(leg.number ?? leg.callsign ?? ""), leg.from.code ?? "", leg.from.sched.map(String.init) ?? ""].joined(separator: "|")
    }
}

/// What this session has searched: kept in memory only, never written.
@MainActor
private enum SearchMemory {
    static var recent: [String] = []
    /// The last number searched and the departures it had, for "Probably XX 123 (sold as)".
    static var lastNumber: (number: String, departs: Set<Int>)?
    /// Airport codes and their zones, from answers seen.
    static var zones: [String: String] = [:]
    static var lastAirport: String?
}

// ---- the screen ------------------------------------------------------------------

struct FlightSearchView: View {
    @ObservedObject var viewModel: RadarViewModel
    @ObservedObject private var client: FlightLookupClient
    /// "Add without checking": what was typed, and the chosen day ("YYYY-MM-DD").
    let withoutChecking: (_ typed: String, _ date: String?) -> Void
    /// "Change alerts and add a note": the chosen leg, the answer it came in, and the role picked, if any.
    let changeAndAdd: (_ leg: FlightSearch.Leg, _ answer: FlightSearch.Answer, _ role: Watch.Role?) -> Void
    /// A flight was added (its watch's id): the sheet goes back to the list with it highlighted.
    let added: (_ id: UUID) -> Void
    /// "Open": a flight already in the list, on its page.
    let open: (_ id: UUID) -> Void
    /// An aircraft found by its tail number or address was tapped: on the
    /// map, followed, with its details open (#219).
    let showAircraft: (_ item: NetworkFeed.Item) -> Void
    /// One already on the map was typed: followed there.
    let follow: (_ hex: String) -> Void
    /// "An aircraft" of the map's search (#219): a tail number, an address or
    /// a flight, and no airline's times, whoever's phone it is.
    let findsAircraft: Bool
    /// That search opened by "Add a flight": a flight's number goes straight
    /// to the form, on the map or not.
    let adding: Bool
    private let initial: String

    @EnvironmentObject private var list: WatchList
    @EnvironmentObject private var tracker: WatchTracker
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @FocusState private var fieldFocused: Bool

    @State private var typed: String
    @State private var day: String
    /// A day chosen on the calendar, shown as its own chip.
    @State private var extraDay: String?
    @State private var showCalendar = false
    @State private var phase: Phase = .idle
    /// It has been asking for 2 s.
    @State private var slow = false
    @State private var pastedLine: String?
    @State private var work: Task<Void, Never>?
    @State private var detail: Detail?
    @State private var otherAirline = false
    @State private var announced = ""
    /// The numbers and days whose `days` were asked already: once each.
    @State private var askedDays: Set<String> = []
    @State private var both: (first: FlightSearch.Leg, second: FlightSearch.Leg, answer: FlightSearch.Answer)?
    @State private var addFailed: String?
    /// The result whose add was not saved: said under its button.
    @State private var failedKey: String?
    /// What was searched for, when it is a flight's number too: it can be
    /// added as one, whatever the field says by then.
    @State private var alsoFlight: String?
    /// What "Alert me when it is near" came to, said under it.
    @State private var watchSaid: String?

    init(viewModel: RadarViewModel, initial: String = "", initialDay: String? = nil,
         withoutChecking: @escaping (_ typed: String, _ date: String?) -> Void,
         changeAndAdd: @escaping (_ leg: FlightSearch.Leg, _ answer: FlightSearch.Answer, _ role: Watch.Role?) -> Void,
         added: @escaping (_ id: UUID) -> Void,
         open: @escaping (_ id: UUID) -> Void = { _ in },
         showAircraft: @escaping (_ item: NetworkFeed.Item) -> Void = { _ in },
         follow: @escaping (_ hex: String) -> Void = { _ in },
         findsAircraft: Bool = false, adding: Bool = false) {
        self.viewModel = viewModel
        _client = ObservedObject(wrappedValue: viewModel.flightClient)
        self.withoutChecking = withoutChecking
        self.changeAndAdd = changeAndAdd
        self.added = added
        self.open = open
        self.showAircraft = showAircraft
        self.follow = follow
        self.findsAircraft = findsAircraft
        self.adding = adding
        self.initial = initial
        _typed = State(initialValue: initial)
        _day = State(initialValue: initialDay ?? WatchWords.dayString(Date()))
    }

    enum Phase: Equatable {
        case idle
        case asking
        case legs(FlightSearch.Answer, FlightSearch.Grouped)
        case flies(number: String, days: [String])
        case route(Route)
        case said(FlightScreens.Said)
        /// An aircraft found by its tail number or address (#219).
        case aircraft(Spotted)
        /// Not seen, by the name it was searched for.
        case notSeen(Ask)
        /// A flight that isn't on the map: it can be added.
        case asFlight
        /// The network could not be asked: "Try again" asks once more.
        case netUnavailable(Ask)
    }

    /// A search for one aircraft: its tail number or its address, and the
    /// name the screen says.
    struct Ask: Equatable {
        var tail: String?
        var hex: String?
        var name: String
    }

    /// What the network has of the aircraft, and when the relay's copy was made.
    struct Spotted: Equatable {
        let item: NetworkFeed.Item
        let at: Date
        let ask: Ask
        static func == (a: Spotted, b: Spotted) -> Bool { a.item.raw.hex == b.item.raw.hex && a.at == b.at && a.ask == b.ask }
    }

    struct Route: Equatable {
        var from: String
        var to: String
        var date: String
        var today: Bool
        var parts: [Part]
    }

    struct Part: Equatable {
        var part: String
        var date: String?
        /// Nothing while it is asked.
        var outcome: FlightLookupClient.Outcome?
    }

    /// A result opened full size. Two are the same only when they are one opening.
    struct Detail: Hashable {
        let id = UUID()
        let leg: FlightSearch.Leg
        let answer: FlightSearch.Answer
        static func == (a: Detail, b: Detail) -> Bool { a.id == b.id }
        func hash(into h: inout Hasher) { h.combine(id) }
    }

    // ---- what the field holds (pure, on the phone: it asks nothing) ----

    static var airlineRefs: [FlightSearch.AirlineRef] {
        WatchTracker.airlines.compactMap { icao in
            AirlineTable.byICAO[icao].map { FlightSearch.AirlineRef(iata: $0.iata, icao: icao, name: $0.name) }
        }.sorted { $0.name < $1.name }
    }

    /// A word or a code to airport codes, from the app's own list.
    static func codes(for word: String) -> [String] {
        let w = word.trimmingCharacters(in: .whitespaces)
        guard !w.isEmpty else { return [] }
        if w.count <= 4, let a = AirportTable.byCode(w) { return [a.code] }
        let folded = AirportTable.fold(w)
        let found = AirportTable.search(w, limit: 8).filter { AirportTable.fold($0.shortCity) == folded }
        let big = found.filter(\.large)
        return (big.isEmpty ? found : big).map(\.code)
    }

    private var query: FlightSearch.Query {
        FlightSearch.read(typed, airlines: Self.airlineRefs, airports: Self.codes(for:))
    }

    /// A flight number among other words in the field ("Flight XX 123",
    /// "XX 123 Jan 10", a line pasted from the system's Paste menu), found
    /// as a pasted text is when the field reads as nothing alone. Nothing is
    /// searched until Search.
    private var typedFind: (number: String, date: String?)? {
        guard case .unreadable = query else { return nil }
        return FlightSearch.fromPaste(typed, airlines: Self.airlineRefs, today: today, locale: .current)
    }

    private var understood: String {
        if let f = typedFind { return FlightScreens.pasted(f.number, f.date) }
        return FlightSearch.understood(query, name: { AirportTable.byCode($0)?.shortCity })
    }

    private var today: String { WatchWords.dayString(Date()) }

    private var reach: (route: Bool, nearOnly: Bool, daysAhead: Int)? {
        if case let .enabled(route, nearOnly, daysAhead) = client.status { return (route, nearOnly, daysAhead) }
        return nil
    }

    /// The airport nearest the radar, or the one used last.
    private var homeAirport: String? {
        if let last = SearchMemory.lastAirport { return last }
        guard viewModel.hasRadar, let home = viewModel.home else { return nil }
        return AirportTable.nearest(home, within: 40)?.code
    }

    private var radarAirport: String? {
        guard viewModel.hasRadar, let home = viewModel.home else { return nil }
        return AirportTable.nearest(home, within: 40)?.code
    }

    /// The field holds a tail number or an address: an aircraft, with no day.
    private var forAircraft: Bool {
        switch query {
        case .tail, .hex: return true
        default: return false
        }
    }

    private var canSearch: Bool {
        if findsAircraft { return !typed.trimmingCharacters(in: .whitespaces).isEmpty }
        switch query {
        case .number, .callsign: return true
        case .tail, .hex: return true
        // a flight and an aircraft: Search asks for the flight, the aircraft
        // is its own chip (#219)
        case .either: return true
        case .route(let from, let to): return from.count == 1 && to.count == 1
        default: return typedFind != nil
        }
    }

    // ---- the screen ----

    var body: some View {
        List {
            fieldSection
            // an aircraft has no day (#219)
            if !forAircraft && !findsAircraft { daySection }
            if !findsAircraft { statusSection }
            if !findsAircraft, typed.trimmingCharacters(in: .whitespaces).isEmpty {
                if phase == .idle { startSection } else { Section { pasteButton } }
            }
            results
            if findsAircraft, let alsoFlight, phase != .idle, phase != .asking {
                Section {
                    Button(SearchWords.addFlight) { withoutChecking(alsoFlight, nil) }
                        .disabled(list.readOnly)
                }
            }
            if !findsAircraft { Section {
                Button(FlightScreens.withoutChecking) { addWithoutChecking() }
                    .disabled(list.readOnly)
                if let addFailed, failedKey == nil { Text(addFailed).foregroundColor(.red) }
            } footer: {
                VStack(alignment: .leading, spacing: 6) {
                    if list.readOnly { Text(WatchWords.newerFile) }
                    if shows {
                        // the credit, at the foot of the results (terms 5.4)
                        Link(WatchWords.credit, destination: URL(string: WatchWords.creditURL)!).font(.caption)
                        Text(WatchWords.notForNavigation).font(.caption2)
                    }
                }
            } }
        }
        .navigationTitle(findsAircraft ? (adding ? SearchWords.byNumber : SearchWords.aircraft) : forAircraft ? FlightScreens.findAircraft : WatchWords.addFlight)
        .navigationBarTitleDisplayMode(.inline)
        .navigationDestination(item: $detail) { d in
            FlightResultDetail(leg: d.leg, answer: d.answer, add: { role in add(d.leg, d.answer, role, also: nil) },
                               changeAndAdd: { changeAndAdd(d.leg, d.answer, nil) }, open: open, failed: $addFailed)
        }
        .sheet(isPresented: $otherAirline) { otherAirlineSheet }
        .confirmationDialog("Add both legs", isPresented: Binding(get: { both != nil }, set: { if !$0 { both = nil } }),
                            titleVisibility: .visible) {
            ForEach(Watch.Role.allCases, id: \.self) { role in
                Button(WatchWords.role(role)) {
                    if let b = both { add(b.first, b.answer, role, also: b.second) }
                    both = nil
                }
            }
            Button("Cancel", role: .cancel) { both = nil }
        }
        .animation(reduceMotion ? nil : .easeOut(duration: 0.2), value: phase)
        .onAppear {
            if canSearch && !initial.isEmpty && phase == .idle { search() } else if typed.isEmpty { fieldFocused = true }
        }
        // The line under the field is read out a second after typing stops,
        // when it has changed. Only read out: nothing is searched.
        .task(id: typed) {
            try? await Task.sleep(for: .seconds(1))
            guard !Task.isCancelled else { return }
            let line = findsAircraft ? "" : understood
            if !line.isEmpty && line != announced {
                announced = line
                AccessibilityNotification.Announcement(line).post()
            }
        }
        .onDisappear { work?.cancel() }
    }

    /// Results are on screen: the credit goes under them.
    private var shows: Bool {
        switch phase {
        case .legs, .route, .flies: return true
        default: return false
        }
    }

    // ---- the field ----

    @ViewBuilder private var fieldSection: some View {
        Section {
            HStack {
                TextField(findsAircraft ? SearchWords.aircraftPlaceholder : FlightScreens.placeholder, text: $typed)
                    .textInputAutocapitalization(.characters)
                    .autocorrectionDisabled()
                    .submitLabel(.search)
                    .focused($fieldFocused)
                    .onSubmit { search() }
                    .accessibilityLabel(findsAircraft ? "Tail number or flight number" : "Flight number or route")
                Button("Search") { search() }
                    .buttonStyle(.borderless)
                    .disabled(!canSearch)
                    .frame(minWidth: 44, minHeight: 44)
            }
            let line = findsAircraft ? "" : understood
            if !line.isEmpty { Text(line).font(.callout).foregroundColor(.secondary) }
            if let pastedLine {
                HStack {
                    Text(pastedLine).font(.callout)
                    Spacer()
                    if canSearch { Button("Search") { search() }.buttonStyle(.borderless) }
                }
            }
            if !findsAircraft { chips }
        }
    }

    /// Chips that finish what was typed: an airline for a bare number, an
    /// airport for a city with several, the other end of a route.
    @ViewBuilder private var chips: some View {
        switch query {
        case .bare(let number):
            chipRow(airlineChoices.map { a in ("\(a.iata) \(a.name)", { typed = "\(a.iata) \(number)"; search() }) }
                    + [("Other airline\u{2026}", { otherAirline = true })])
        case .route(let from, let to) where from.count > 1 || to.count > 1:
            if from.count > 1, let other = to.first {
                chipRow(from.map { code in (WatchWords.airport(code: code), { typed = "\(code) to \(other)"; search() }) })
            } else if let other = from.first {
                chipRow(to.map { code in (WatchWords.airport(code: code), { typed = "\(other) to \(code)"; search() }) })
            }
        case .from(let codes):
            if let code = codes.first {
                chipRow(recent(\.destination, not: code).map { d in (WatchWords.airport(code: d), { typed = "\(code) to \(d)"; search() }) })
            }
        case .to(let codes):
            if let code = codes.first {
                chipRow(recent(\.origin, not: code).map { o in (WatchWords.airport(code: o), { typed = "\(o) to \(code)"; search() }) })
            }
        case .airportOnly(let codes):
            if let code = codes.first {
                chipRow([("From \(code)\u{2026}", { typed = "\(code) to "; fieldFocused = true }),
                         ("To \(code)\u{2026}", { typed = "to \(code)"; fieldFocused = true })])
            }
        case let .either(flight, aircraft):
            // never one guessed: both readings, as buttons (#219)
            chipRow([(FlightSearch.choice(flight), { searchChosen(flight) }),
                     (FlightSearch.choice(aircraft), { searchChosen(aircraft) })])
        default:
            EmptyView()
        }
    }

    private func chipRow(_ items: [(String, () -> Void)]) -> some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: 8) {
                ForEach(Array(items.enumerated()), id: \.offset) { _, item in
                    Button(item.0, action: item.1)
                        .buttonStyle(.bordered)
                        .frame(minHeight: 44)
                }
            }
        }
    }

    /// The airlines for a bare number: those this phone added before, then
    /// those most heard at the radar.
    private var airlineChoices: [FlightSearch.AirlineRef] {
        let refs = Self.airlineRefs
        var order: [String] = []
        for w in list.watches where w.target.kind == .flight {
            if let cs = w.target.callsign, cs.count > 3 { order.append(String(cs.prefix(3))) }
        }
        var heard: [String: Int] = [:]
        let known = Set(refs.map(\.icao))
        for p in viewModel.planes.values {
            let icao = String(p.cs.prefix(3))
            if known.contains(icao) { heard[icao, default: 0] += 1 }
        }
        order += heard.sorted { $0.value > $1.value }.prefix(4).map(\.key)
        var seen = Set<String>()
        return order.filter { seen.insert($0).inserted }.compactMap { icao in refs.first { $0.icao == icao } }
    }

    /// Airports at one end of the flights in the list, most recent first.
    private func recent(_ end: KeyPath<Watch.Matched, String?>, not code: String) -> [String] {
        var seen = Set<String>([code])
        return list.watches.reversed().compactMap { $0.matched?[keyPath: end] }.filter { seen.insert($0).inserted }.prefix(5).map { $0 }
    }

    private var otherAirlineSheet: some View {
        OtherAirlinePicker(airlines: Self.airlineRefs) { a in
            otherAirline = false
            if case .bare(let number) = query {
                typed = "\(a.iata) \(number)"
                search()
            }
        }
    }

    // ---- the day ----

    private var dayRange: ClosedRange<Date> {
        let cal = Calendar.current
        let start = cal.startOfDay(for: Date())
        return (cal.date(byAdding: .day, value: -1, to: start) ?? start)...(cal.date(byAdding: .day, value: 365, to: start) ?? start)
    }

    @ViewBuilder private var daySection: some View {
        Section {
            let chips = FlightSearch.dayChips(today: today)
            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 8) {
                    ForEach(chips, id: \.date) { c in dayChip(c.label, spoken: c.spoken, date: c.date) }
                    if let extra = extraDay, !chips.contains(where: { $0.date == extra }) {
                        dayChip(FlightScreens.dayWords(extra), spoken: FlightScreens.spokenDay(extra), date: extra)
                    }
                    Button("Choose a day\u{2026}") {
                        fieldFocused = false
                        withAnimation(reduceMotion ? nil : .default) { showCalendar.toggle() }
                    }
                    .buttonStyle(.bordered)
                    .frame(minHeight: 44)
                    .accessibilityHint(showCalendar ? "Closes the calendar" : "Opens a calendar to choose the day")
                }
            }
            if showCalendar {
                // the calendar inside the screen, never the compact pop-up
                DatePicker("Day", selection: Binding(get: { WatchWords.day(day) ?? Date() },
                                                     set: { pick(WatchWords.dayString($0)); showCalendar = false }),
                           in: dayRange, displayedComponents: .date)
                    .datePickerStyle(.graphical)
                    .labelsHidden()
            }
        } footer: {
            Text("The day at the airport, as on a ticket.")
        }
    }

    private func dayChip(_ label: String, spoken: String, date: String) -> some View {
        let chosen = date == day
        return Button(label) { pick(date) }
            .buttonStyle(.bordered)
            .tint(chosen ? .accentColor : .secondary)
            .fontWeight(chosen ? .semibold : .regular)
            .frame(minHeight: 44)
            .accessibilityLabel(spoken)
            .accessibilityAddTraits(chosen ? .isSelected : [])
    }

    /// A day chosen: searched again only when a result was showing.
    private func pick(_ date: String) {
        guard date != day else { return }
        day = date
        if !FlightSearch.dayChips(today: today).contains(where: { $0.date == date }) { extraDay = date }
        switch phase {
        // an aircraft is where it is today: the day changes nothing to ask
        case .idle, .asking, .aircraft, .notSeen, .asFlight, .netUnavailable: break
        default: if canSearch { search() }
        }
    }

    // ---- what the relay said about this phone ----

    @ViewBuilder private var statusSection: some View {
        let line: String? = {
            switch client.status {
            case .notEnabled: return FlightScreens.notEnabled
            case .unavailable(let words): return words.isEmpty ? FlightScreens.noAnswer : words
            case .enabled(let route, let nearOnly, _):
                if nearOnly { return FlightScreens.nearOnly }
                if !route, case .route = query { return FlightScreens.routePaused }
                return nil
            case .unknown: return nil
            }
        }()
        if let line {
            Section {
                Text(line)
                Button(FlightScreens.withoutChecking) { addWithoutChecking() }.disabled(list.readOnly)
            }
        }
    }

    // ---- with the field empty ----

    @ViewBuilder private var startSection: some View {
        Section {
            if let code = homeAirport {
                chipRow([("From \(code)\u{2026}", { typed = "\(code) to "; fieldFocused = true }),
                         ("To \(code)\u{2026}", { typed = "to \(code)"; fieldFocused = true })])
            }
            ForEach(SearchMemory.recent, id: \.self) { r in
                Button { typed = r; search() } label: { Label(r, systemImage: "clock.arrow.circlepath") }
            }
            pasteButton
            Text(FlightScreens.examples).font(.footnote).foregroundColor(.secondary)
        }
    }

    /// Shown whenever the field is empty, after a search too.
    private var pasteButton: some View {
        PasteButton(payloadType: String.self) { texts in
            Task { @MainActor in paste(texts.first ?? "") }
        }
    }

    /// A pasted text: only its flight number and a date are taken,
    /// and nothing is searched until Search.
    private func paste(_ text: String) {
        guard let found = FlightSearch.fromPaste(text, airlines: Self.airlineRefs, today: today, locale: .current) else {
            pastedLine = FlightScreens.noPaste
            return
        }
        use(found)
        pastedLine = FlightScreens.pasted(found.number, found.date)
    }

    /// The field takes a found number, and the day its date.
    private func use(_ found: (number: String, date: String?)) {
        typed = found.number
        if let date = found.date {
            day = date
            if !FlightSearch.dayChips(today: today).contains(where: { $0.date == date }) { extraDay = date }
        }
    }

    // ---- results ----

    @ViewBuilder private var results: some View {
        switch phase {
        case .idle:
            EmptyView()
        case .asking:
            Section {
                // a card's shape while asking: VoiceOver hears "Searching" once instead
                VStack(alignment: .leading, spacing: 6) {
                    Text("Example Air 123").font(.headline)
                    Text("QQA 8:05 am to RDU 9:20 am")
                    Text("Exampleton · Gate C19").font(.caption)
                }
                .redacted(reason: .placeholder)
                .accessibilityHidden(true)
                if slow { Text(FlightScreens.slow).foregroundColor(.secondary) }
            }
        case .said(let said):
            saidSection(said)
        case .flies(let number, let days):
            Section {
                Text(FlightScreens.notOnDay(number, day))
                Text(FlightScreens.flies(days))
                chipRow(days.map { d in (FlightScreens.shortDay(d), { pick(d); search() }) })
            }
        case .legs(let answer, let g):
            legsSections(answer, g)
        case .route(let r):
            routeSections(r)
        case .aircraft(let s):
            spottedSection(s)
        case .notSeen(let ask):
            Section {
                Text(FlightScreens.notSeen(ask.name))
                if WatchTracker.tailWatches {
                    Button(FlightScreens.keepAnEye(ask.name)) { keepAnEye(ask) }
                        .frame(minHeight: 44)
                        .disabled(list.readOnly)
                        .accessibilityHint("Adds it to your list")
                }
                if let watchSaid { Text(watchSaid).font(.footnote).foregroundColor(.secondary) }
            }
        case .asFlight:
            Section { Text(SearchWords.notOnMap) }
        case .netUnavailable(let ask):
            Section {
                Text(FlightScreens.netUnavailable)
                Button("Try again") { run { await findAircraft(ask) } }
            }
        }
    }

    /// The aircraft found: one row, which puts it on the map, follows it
    /// and opens its details.
    @ViewBuilder private func spottedSection(_ s: Spotted) -> some View {
        let raw = s.item.raw
        let row = FlightScreens.foundRow(
            registration: s.item.registration, searched: s.ask.name, type: s.item.extra.t,
            callsign: raw.flight.map { $0.trimmingCharacters(in: .whitespaces) }.flatMap { $0.isEmpty ? nil : $0 },
            altitude: FlightScreens.altitude(feet: raw.altBaro?.feetValue, ground: raw.altBaro?.isGround == true),
            fromYouNm: viewModel.me.flatMap { me in raw.lat.flatMap { la in raw.lon.map { NetLattice.nm(me.lat, me.lon, la, $0) } } },
            fromRadarNm: viewModel.hasRadar ? viewModel.home.flatMap { h in raw.lat.flatMap { la in raw.lon.map { NetLattice.nm(h.lat, h.lon, la, $0) } } } : nil,
            ageS: Int(Date().timeIntervalSince(s.at)))
        Section {
            Button { showAircraft(s.item) } label: {
                VStack(alignment: .leading, spacing: 4) {
                    Text(row.title).font(.headline).foregroundColor(.primary)
                    ForEach(row.lines, id: \.self) { Text($0).font(.subheadline).foregroundColor(.secondary) }
                }
                .frame(maxWidth: .infinity, minHeight: 44, alignment: .leading)
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .accessibilityElement(children: .ignore)
            .accessibilityLabel(([row.title] + row.lines).joined(separator: ", "))
            .accessibilityHint("Shows it on the map, follows it and opens its details")
            .accessibilityAddTraits(.isButton)
        } footer: {
            // the network's data, and its licence (as under the map)
            Text(NetworkCredit.current.credit).font(.caption)
        }
    }

    @ViewBuilder private func saidSection(_ said: FlightScreens.Said) -> some View {
        Section {
            Text(said.line)
            ForEach(said.steps.filter { $0 != .withoutChecking }, id: \.self) { step in
                switch step {
                case .tryAgain: Button("Try again") { search() }
                case .byRoute: Button("Search by route") { typed = homeAirport.map { "\($0) to " } ?? ""; phase = .idle; fieldFocused = true }
                case .searchNumber: Button("Search a flight number") { typed = ""; phase = .idle; fieldFocused = true }
                case .withoutChecking: EmptyView()
                }
            }
            if said.steps.contains(.withoutChecking) {
                Button(FlightScreens.withoutChecking) { addWithoutChecking() }.disabled(list.readOnly)
            }
        }
    }

    @ViewBuilder private func legsSections(_ answer: FlightSearch.Answer, _ g: FlightSearch.Grouped) -> some View {
        if g.legs.count >= 2 {
            Section {
                ForEach(g.legs, id: \.key) { leg in card(leg, answer, marks: yours(leg)) }
                if FlightScreens.bothNew(g.legs, in: list.watches) {
                    Button("Both legs") { both = (g.legs[0], g.legs[1], answer) }
                        .disabled(list.readOnly)
                }
            } header: {
                Text(FlightScreens.legs(g.legs.count))
            }
        } else {
            ForEach(g.legs, id: \.key) { leg in Section { card(leg, answer) } }
        }
        ForEach(g.others, id: \.key) { leg in Section { card(leg, answer) } }
        if !g.alsoLands.isEmpty {
            Section {
                ForEach(g.alsoLands, id: \.key) { leg in card(leg, answer) }
            } header: {
                Text(FlightScreens.alsoLands(day, left: g.alsoLands.first.flatMap(FlightScreens.departureDay)))
            }
        }
    }

    @ViewBuilder private func routeSections(_ r: Route) -> some View {
        Section {
            Button(FlightScreens.searchTheNumber) { typed = ""; phase = .idle; fieldFocused = true }
                .font(.callout)
        }
        let answered = r.parts.compactMap { p -> FlightSearch.Answer? in
            if case .answer(let a) = p.outcome { return a }
            return nil
        }
        if !r.today && answered.count == r.parts.count && !answered.isEmpty {
            Section { Text(FlightScreens.allDay(r.date)).font(.subheadline) }
        }
        let lists = routeLists(r)
        ForEach(Array(r.parts.enumerated()), id: \.offset) { i, p in
            partSection(r, i, p, flights: lists[i])
        }
        if r.today {
            Section {
                Button("Earlier today") { more(r, earlier: true) }
                Button("Later") { more(r, earlier: false) }
            }
        }
        if answered.allSatisfy({ ($0.flights ?? []).isEmpty }) && !answered.isEmpty {
            Section { Text(FlightScreens.oneAtATime).font(.footnote).foregroundColor(.secondary) }
        }
    }

    /// Each part's flights, a flight shown once across the parts.
    private func routeLists(_ r: Route) -> [[FlightSearch.Leg]] {
        var seen = Set<String>()
        return r.parts.map { p in
            guard case .answer(let a) = p.outcome else { return [] }
            return (a.flights ?? []).filter { seen.insert(FlightScreens.key($0)).inserted }
        }
    }

    @ViewBuilder private func partSection(_ r: Route, _ i: Int, _ p: Part, flights: [FlightSearch.Leg]) -> some View {
        switch p.outcome {
        case nil:
            Section { HStack { ProgressView(); Text(FlightScreens.searching).foregroundColor(.secondary) } }
        case .answer(let a)?:
            let between = a.window.map { w -> (String, String) in
                let end = Watch.Schedule.End(code: r.from, tz: w.tz)
                return (FlightSearch.Words.time(w.from, end: end), FlightSearch.Words.time(w.to, end: end))
            }
            Section {
                if flights.isEmpty && (a.flights ?? []).isEmpty {
                    Text(FlightScreens.noFlights(r.from, r.to, between: between))
                }
                ForEach(flights, id: \.key) { leg in
                    card(leg, a, marks: soldAs(leg).map { [$0] } ?? [])
                }
            } header: {
                if let between, r.today || r.parts.count == 1 { Text(FlightScreens.window(between.0, between.1)) }
            }
        case .refused(let reason, let words, _, let resets, let resumes)?:
            saidSection(FlightScreens.refused(reason: reason, words: words, resetsAt: resets.map(WatchWords.clock),
                                              resumes: resumes, route: true, daysAhead: reach?.daysAhead))
        case .notEnabled?:
            saidSection(.init(line: FlightScreens.notEnabled, steps: [.withoutChecking]))
        case .noAnswer?:
            Section {
                Text(FlightScreens.noAnswer)
                Button("Try again") { refetch(r, i) }
            }
        }
    }

    /// "Probably yours": a leg with the radar's airport at one end.
    private func yours(_ leg: FlightSearch.Leg) -> [String] {
        guard let code = radarAirport, leg.from.code == code || leg.to.code == code else { return [] }
        return [FlightScreens.probablyYours]
    }

    /// "Probably XX 123 (sold as)": a route result leaving when the number
    /// searched in this session does.
    private func soldAs(_ leg: FlightSearch.Leg) -> String? {
        guard let last = SearchMemory.lastNumber, let t = leg.from.sched, last.departs.contains(t),
              FlightScreens.clean(leg.number ?? "") != FlightScreens.clean(last.number) else { return nil }
        return FlightScreens.soldAs(last.number)
    }

    /// A result: a tap on it opens its page, and the button under it adds it.
    private func card(_ leg: FlightSearch.Leg, _ answer: FlightSearch.Answer, marks: [String] = []) -> some View {
        let mine = FlightScreens.already(leg, in: list.watches)
        return VStack(alignment: .leading, spacing: 4) {
            Button { detail = Detail(leg: leg, answer: answer) } label: {
                FlightResultCard(leg: leg, answer: answer, marks: marks + (mine != nil ? [FlightScreens.already] : []))
            }
            .buttonStyle(.plain)
            .accessibilityHint("Opens its details")
            if let mine {
                Button("Open") { open(mine.id) }
                    .buttonStyle(.bordered)
                    .frame(minHeight: 44)
            } else {
                Menu {
                    Section(FlightScreens.addAs) {
                        ForEach(Watch.Role.allCases, id: \.self) { role in
                            Button(WatchWords.role(role)) {
                                add(leg, answer, role, also: nil)
                                if let addFailed { AccessibilityNotification.Announcement(addFailed).post() }
                            }
                        }
                    }
                } label: {
                    Label(FlightScreens.add, systemImage: "plus").frame(maxWidth: .infinity, minHeight: 30)
                }
                .buttonStyle(.borderedProminent)
                .frame(minHeight: 44)
                .disabled(list.readOnly)
                .accessibilityLabel("\(FlightScreens.add), \(FlightScreens.title(leg))")
                if let addFailed, failedKey == leg.key { Text(addFailed).font(.footnote).foregroundColor(.red) }
            }
        }
        .padding(.bottom, 4)
    }

    // ---- asking ----

    /// Search for what the field holds, on the chosen day. A new search
    /// takes the place of one still asking.
    private func search() {
        // nothing to search: nothing is kept, and the field stays as it is
        guard canSearch else { return }
        if findsAircraft { searchAircraft(); return }
        // "Flight XX 123 Jan 10" in the field: its number and day, as a paste.
        let found = typedFind
        if let found { use(found) }
        let text = found?.number ?? typed.trimmingCharacters(in: .whitespaces)
        let q = found.map { FlightSearch.read($0.number, airlines: Self.airlineRefs, airports: Self.codes(for:)) } ?? query
        fieldFocused = false
        pastedLine = nil
        addFailed = nil
        SearchMemory.recent.removeAll { $0 == text }
        SearchMemory.recent.insert(text, at: 0)
        SearchMemory.recent = Array(SearchMemory.recent.prefix(5))
        let line = FlightSearch.understood(q, name: { AirportTable.byCode($0)?.shortCity })
        switch q {
        case let .number(code, number, _):
            run { await findNumber(code + number, shown: line.isEmpty ? "\(code) \(number)" : line) }
        case let .callsign(cs):
            run { await findCallsign(cs) }
        case let .route(from, to):
            if let f = from.first, let t = to.first {
                SearchMemory.lastAirport = f
                run { await findRoute(f, t) }
            }
        case .tail, .hex:
            searchChosen(q)
        case let .either(flight, _):
            // Search, Return, "Search again" and a day ask for the flight;
            // the aircraft is one tap away on its chip
            searchChosen(flight)
        default:
            break
        }
    }

    /// "An aircraft" of the map's search, as at the radar's screen: one on the
    /// map is followed at once; else a tail number or an address is asked of
    /// the network, and shown at once when found. A flight's number can be
    /// added, and never asks for its times. Text that reads as both offers
    /// both, and picks neither. From "Add a flight" (`adding`) a flight's
    /// number opens the form at once instead.
    private func searchAircraft() {
        fieldFocused = false
        let text = typed.trimmingCharacters(in: .whitespaces)
        let ask: Ask? = {
            var q = query
            if case let .either(_, aircraft) = q { q = aircraft }
            switch q {
            case let .tail(reg): return Ask(tail: reg, hex: nil, name: reg)
            case let .hex(hex): return Ask(tail: nil, hex: hex, name: hex.uppercased())
            default: return nil
            }
        }()
        // an airline the app doesn't know: only the form can say so, and take
        // what air traffic control calls the flight
        var unknownAirline = false
        let callsigns: [String] = {
            switch WatchFlightNumber.parse(text, iataToIcao: WatchTracker.iataToIcao) {
            case let .callsign(cs): return [cs]
            case let .airline(_, _, all): return all
            case .unknownAirline: unknownAirline = true; return []
            case .invalid: return []
            }
        }()
        // "Add a flight": a tail number is looked for, anything else that
        // reads as a flight is one
        if adding, ask?.tail == nil, !callsigns.isEmpty || (ask == nil && unknownAirline) {
            // back from the form, nothing is left here of an earlier search
            work?.cancel()
            phase = .idle
            alsoFlight = nil
            withoutChecking(text, nil)
            return
        }
        alsoFlight = callsigns.isEmpty ? nil : text
        if let hex = viewModel.onMap(callsigns: adding ? [] : callsigns, tail: ask?.tail) { follow(hex); return }
        run {
            guard let ask else {
                phase = callsigns.isEmpty ? .said(.init(line: SearchWords.invalid, steps: [])) : .asFlight
                return
            }
            await findAircraft(ask)
            if !Task.isCancelled, callsigns.isEmpty, case let .aircraft(s) = phase { showAircraft(s.item) }
        }
    }

    /// One of the two readings the field offered (#219), or an aircraft:
    /// asked as if it were all that was typed.
    private func searchChosen(_ q: FlightSearch.Query) {
        addFailed = nil
        fieldFocused = false
        switch q {
        case let .number(code, number, airline):
            run { await findNumber(code + number, shown: airline.map { "\($0) \(number)" } ?? "\(code) \(number)") }
        case let .callsign(cs):
            run { await findCallsign(cs) }
        case let .tail(reg):
            run { await findAircraft(Ask(tail: reg, hex: nil, name: reg)) }
        case let .hex(hex):
            run { await findAircraft(Ask(tail: nil, hex: hex, name: hex.uppercased())) }
        default:
            break
        }
    }

    /// One aircraft anywhere the network sees it, on every phone, with or
    /// without a radar (#219): asked of the relay once for each search.
    /// One the phone already knows to be hidden is said as not seen, and
    /// nothing is asked; so is one the answer says is hidden.
    private func findAircraft(_ ask: Ask) async {
        watchSaid = nil
        guard viewModel.networkOn, !viewModel.isDemo else {
            phase = .said(.init(line: FlightScreens.networkOff, steps: []))
            return
        }
        if viewModel.knowsHidden(tail: ask.tail, hex: ask.hex) { phase = .notSeen(ask); return }
        let out = await viewModel.findAircraft(tail: ask.tail, hex: ask.hex)
        guard !Task.isCancelled else { return }
        switch out {
        case let .found(item, at):
            if WatchRules.isHidden(dbFlags: item.raw.dbFlags) || viewModel.isHidden(item.raw.hex) {
                phase = .notSeen(ask)
            } else {
                phase = .aircraft(Spotted(item: item, at: at, ask: ask))
            }
        case .notSeen:
            phase = .notSeen(ask)
        case .unavailable:
            phase = .netUnavailable(ask)
        }
    }

    /// "Alert me when N12345 is near": an aircraft watch by its tail number (or
    /// address), through the list's own rules. Nothing the phone knows of
    /// the aircraft is passed, so the reply is the same whether or not it is
    /// a hidden one: the search already said it is not seen, and this must
    /// not say otherwise. The watch itself never sees a hidden one (#219).
    private func keepAnEye(_ ask: Ask) {
        switch tracker.keepAnEye(reg: ask.tail, hex: ask.hex) {
        case .added:
            let near = WatchListReporter.shared.covering ? WatchAlertWords.nearAdded : FlightScreens.watchNear
            watchSaid = viewModel.hasRadar ? near : FlightScreens.watchNoRadar
        case .refused: watchSaid = WatchWords.cantBeWatched
        case .failed: watchSaid = list.readOnly ? WatchWords.newerFile : WatchWords.notSaved
        }
        if let watchSaid { AccessibilityNotification.Announcement(watchSaid).post() }
    }

    private func run(_ ask: @escaping @MainActor () async -> Void) {
        work?.cancel()
        phase = .asking
        slow = false
        AccessibilityNotification.Announcement(FlightScreens.searching).post()
        work = Task { @MainActor in
            let late = Task { @MainActor in
                try? await Task.sleep(for: .seconds(2))
                if !Task.isCancelled { slow = true }
            }
            await ask()
            late.cancel()
            guard !Task.isCancelled else { return }
            announceResult()
        }
    }

    /// "3 flights found", or the line, said once without moving the focus.
    private func announceResult() {
        let text: String
        switch phase {
        case .legs(_, let g): text = FlightScreens.found(g.legs.count + g.others.count + g.alsoLands.count)
        case .route(let r):
            let n = r.parts.reduce(0) { n, p in
                if case .answer(let a) = p.outcome { return n + (a.flights ?? []).count }
                return n
            }
            text = FlightScreens.found(n)
        case .flies(let number, let days): text = FlightScreens.notOnDay(number, day) + " " + FlightScreens.flies(days)
        case .said(let s): text = s.line
        case .aircraft(let s): text = "Found " + (s.item.registration ?? s.ask.name)
        case .notSeen(let ask): text = FlightScreens.notSeen(ask.name)
        case .asFlight: text = SearchWords.notOnMap
        case .netUnavailable: text = FlightScreens.netUnavailable
        default: return
        }
        AccessibilityNotification.Announcement(text).post()
    }

    /// Too far ahead: said, and nothing is spent.
    private var tooFar: Bool {
        guard let reach else { return false }
        return FlightSearch.beyondReach(date: day, today: today, daysAhead: reach.daysAhead)
    }

    private func findNumber(_ number: String, shown: String) async {
        if tooFar { phase = .said(.init(line: FlightScreens.farAhead(reach?.daysAhead ?? 0), steps: [.withoutChecking])); return }
        let out = await client.find(number: number, date: day, by: "number", forWatch: false)
        guard !Task.isCancelled else { return }
        guard case .answer(let a) = out else { phase = .said(said(out, route: false)); return }
        if !(a.legs ?? []).isEmpty { show(a, number: shown); return }
        // not that day: the days it flies, asked once for each number and day
        let key = number + "|" + day
        guard !askedDays.contains(key) else {
            phase = .said(.init(line: FlightScreens.notOnDay(shown, day), steps: [.byRoute, .withoutChecking]))
            return
        }
        askedDays.insert(key)
        let near = await client.days(number: number, date: day)
        guard !Task.isCancelled else { return }
        if case .answer(let d) = near, let days = d.days {
            phase = days.isEmpty ? .said(.init(line: FlightScreens.noneNear(shown), steps: [.byRoute, .withoutChecking]))
                                 : .flies(number: shown, days: days)
        } else {
            phase = .said(.init(line: FlightScreens.notOnDay(shown, day), steps: [.withoutChecking]))
        }
    }

    /// A callsign, then once more as a number; never the days it flies.
    private func findCallsign(_ cs: String) async {
        if tooFar { phase = .said(.init(line: FlightScreens.farAhead(reach?.daysAhead ?? 0), steps: [.withoutChecking])); return }
        let first = await client.find(number: cs, date: day, by: "callsign", forWatch: false)
        guard !Task.isCancelled else { return }
        guard case .answer(let a) = first else { phase = .said(said(first, route: false)); return }
        if !(a.legs ?? []).isEmpty { show(a, number: cs); return }
        let again = await client.find(number: cs, date: day, by: "number", forWatch: false)
        guard !Task.isCancelled else { return }
        guard case .answer(let b) = again else { phase = .said(said(again, route: false)); return }
        if !(b.legs ?? []).isEmpty { show(b, number: cs); return }
        phase = .said(.init(line: FlightScreens.callsignNone(cs, day), steps: [.withoutChecking, .byRoute]))
    }

    private func show(_ a: FlightSearch.Answer, number: String) {
        let legs = a.legs ?? []
        var g = FlightSearch.group(legs, chosenDate: day)
        if g.legs.isEmpty && g.others.isEmpty && g.alsoLands.isEmpty {
            // nothing grouped: each its own card, once
            var seen = Set<String>()
            g.others = legs.filter { seen.insert(FlightScreens.key($0)).inserted }
        }
        for leg in legs {
            for e in [leg.from, leg.to] { if let c = e.code, let tz = e.tz { SearchMemory.zones[c] = tz } }
        }
        SearchMemory.lastNumber = (legs.first?.number ?? number, Set(legs.compactMap(\.from.sched)))
        phase = .legs(a, g)
    }

    private func said(_ out: FlightLookupClient.Outcome, route: Bool) -> FlightScreens.Said {
        switch out {
        case .answer: return .init(line: FlightScreens.noAnswer, steps: [.tryAgain, .withoutChecking])
        case let .refused(reason, words, _, resets, resumes):
            return FlightScreens.refused(reason: reason, words: words, resetsAt: resets.map(WatchWords.clock),
                                         resumes: resumes, route: route, daysAhead: reach?.daysAhead)
        case .notEnabled: return .init(line: FlightScreens.notEnabled, steps: [.withoutChecking])
        case .noAnswer: return .init(line: FlightScreens.noAnswer, steps: [.tryAgain, .withoutChecking])
        }
    }

    /// The origin's own today: its zone from an earlier answer, else the phone's.
    private func originToday(_ code: String) -> String {
        let zone = SearchMemory.zones[code].flatMap(TimeZone.init(identifier:)) ?? .current
        return FlightScreens.localDay(Int(Date().timeIntervalSince1970), zone: zone)
    }

    /// Today: the rest of the day from now first. Any other day: the whole
    /// day, in its two halves.
    private func findRoute(_ from: String, _ to: String) async {
        if let reach, !reach.route {
            phase = .said(.init(line: FlightScreens.routePaused, steps: [.searchNumber, .withoutChecking]))
            return
        }
        if tooFar { phase = .said(.init(line: FlightScreens.farAhead(reach?.daysAhead ?? 0), steps: [.withoutChecking])); return }
        let isToday = day == originToday(from)
        var r = Route(from: from, to: to, date: day, today: isToday,
                      parts: isToday ? [Part(part: "rest", date: nil)] : [Part(part: "early", date: day), Part(part: "late", date: day)])
        phase = .route(r)
        if isToday {
            r.parts[0].outcome = await client.route(from: from, to: to, date: nil, part: "rest")
        } else {
            async let early = client.route(from: from, to: to, date: day, part: "early")
            async let late = client.route(from: from, to: to, date: day, part: "late")
            r.parts[0].outcome = await early
            r.parts[1].outcome = await late
        }
        guard !Task.isCancelled else { return }
        phase = .route(r)
    }

    /// "Earlier today": today's halves the rest of the day did not cover.
    /// "Later": tomorrow's first half.
    private func more(_ r: Route, earlier: Bool) {
        var next = r
        let wanted: [Part]
        if earlier {
            wanted = [Part(part: "early", date: r.date), Part(part: "late", date: r.date)]
                .filter { p in !r.parts.contains { $0.part == p.part && $0.date == p.date } }
        } else {
            let tomorrow = WatchWords.day(r.date).flatMap { Calendar.current.date(byAdding: .day, value: 1, to: $0) }
                .map { WatchWords.dayString($0) } ?? r.date
            wanted = [Part(part: "early", date: tomorrow)].filter { p in !r.parts.contains { $0.part == p.part && $0.date == p.date } }
        }
        guard !wanted.isEmpty else { return }
        next.parts += wanted
        phase = .route(next)
        work?.cancel()
        work = Task { @MainActor in
            var done = next
            for (i, p) in done.parts.enumerated() where p.outcome == nil {
                done.parts[i].outcome = await client.route(from: r.from, to: r.to, date: p.date, part: p.part)
                guard !Task.isCancelled else { return }
            }
            phase = .route(done)
            announceResult()
        }
    }

    private func refetch(_ r: Route, _ i: Int) {
        var next = r
        next.parts[i].outcome = nil
        phase = .route(next)
        work?.cancel()
        work = Task { @MainActor in
            let p = next.parts[i]
            next.parts[i].outcome = await client.route(from: r.from, to: r.to, date: p.date, part: p.part)
            guard !Task.isCancelled else { return }
            phase = .route(next)
        }
    }

    // ---- adding ----

    private func add(_ leg: FlightSearch.Leg, _ answer: FlightSearch.Answer, _ role: Watch.Role, also: FlightSearch.Leg?) {
        addFailed = nil
        failedKey = also == nil ? leg.key : nil
        switch tracker.searched(leg, answer: answer, role: role, also: also) {
        case .added(let w): added(w.id)
        case .refused: addFailed = WatchWords.cantBeWatched
        case .failed: addFailed = list.readOnly ? WatchWords.newerFile : WatchWords.notSaved
        }
    }

    /// The form, with the number typed (never a route) and the day.
    private func addWithoutChecking() {
        switch query {
        case .number, .callsign, .bare: withoutChecking(typed.trimmingCharacters(in: .whitespaces), day)
        default: withoutChecking("", day)
        }
    }
}

private extension FlightSearch.Leg {
    var key: String { FlightScreens.key(self) }
}

// ---- a result -------------------------------------------------------------------

/// One leg, as a card: each airport's own local time (the scheduled one
/// struck through when changed), the status in words with its symbol, the
/// terminal and gate when given, and the aircraft's model. Read by
/// VoiceOver as one sentence.
struct FlightResultCard: View {
    let leg: FlightSearch.Leg
    let answer: FlightSearch.Answer
    var marks: [String] = []
    @Environment(\.dynamicTypeSize) private var typeSize

    static func city(_ e: FlightSearch.Leg.End) -> String {
        if let code = e.code, let a = AirportTable.byCode(code) { return a.shortCity }
        return e.city ?? e.name ?? e.code ?? "an airport"
    }

    var body: some View {
        let s = FlightSearch.schedule(from: leg, answer: answer, shown: nil)
        let said = FlightSearch.Words.status(s, now: WatchList.now())
        // with large text the two ends stack
        let layout = typeSize.isAccessibilitySize ? AnyLayout(VStackLayout(alignment: .leading, spacing: 8))
                                                  : AnyLayout(HStackLayout(alignment: .top, spacing: 8))
        VStack(alignment: .leading, spacing: 6) {
            HStack(alignment: .firstTextBaseline) {
                Text(FlightScreens.title(leg)).font(.headline)
                Spacer(minLength: 8)
                if !said.words.isEmpty {
                    // never by colour alone: the words and a symbol
                    Label(said.words, systemImage: said.symbol).font(.subheadline)
                }
            }
            layout {
                column(leg.from)
                if let a = leg.from.sched, let b = leg.to.sched, b > a {
                    Text(WatchWords.duration(b - a)).font(.caption).foregroundColor(.secondary)
                        .frame(maxWidth: typeSize.isAccessibilitySize ? nil : .infinity)
                }
                column(leg.to)
            }
            if let share = FlightScreens.codeshare(leg, operatorName: { AirlineTable.byICAO[$0]?.name }) {
                Text(share).font(.footnote)
            }
            if let plane = FlightScreens.aircraft(leg) { Text(plane).font(.footnote) }
            if FlightScreens.notLive(leg) { Text(WatchWords.notLive).font(.footnote).foregroundColor(.secondary) }
            ForEach(marks, id: \.self) { Text($0).font(.footnote.weight(.semibold)) }
        }
        .padding(.vertical, 4)
        .frame(minHeight: 44)
        .contentShape(Rectangle())
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(FlightScreens.spoken(leg, status: said.words, city: Self.city) + (marks.isEmpty ? "" : " " + marks.joined(separator: ". ") + "."))
    }

    @ViewBuilder private func column(_ e: FlightSearch.Leg.End) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(e.code ?? "").font(.title3.weight(.bold).monospaced())
            if let w = e.end, let now = w.revised ?? w.sched {
                HStack(spacing: 4) {
                    if let sched = w.sched, w.revised != nil, w.revised != sched {
                        Text(FlightSearch.Words.time(sched, end: w)).strikethrough().foregroundColor(.secondary)
                    }
                    Text(FlightSearch.Words.time(now, end: w)).font(.headline)
                    if let start = leg.from.end, let dep = start.revised ?? start.sched {
                        let shift = FlightSearch.Words.dayShift(now, from: dep, end: w, start: start)
                        if shift != 0 { Text(shift > 0 ? "+\(shift)" : "\u{2212}\(-shift)").font(.caption) }
                    }
                }
                Text(Self.city(e) + " · " + FlightScreens.dayWords(FlightScreens.localDay(now, zone: FlightScreens.zone(e))))
                    .font(.caption)
                let place = [e.terminal.map { "Terminal \($0)" }, e.gate.map { "Gate \($0)" }, e.belt.map { "Belt \($0)" }]
                    .compactMap { $0 }
                if !place.isEmpty { Text(place.joined(separator: " · ")).font(.caption) }
                if let yours = FlightSearch.Words.yourTime(now, end: w, phone: .current) {
                    Text("\(FlightSearch.Words.time(now, end: w)) in \(Self.city(e)) (\(yours))")
                        .font(.caption2).foregroundColor(.secondary)
                }
            }
        }
    }
}

/// A result opened full size: its facts, and one tap to add it.
private struct FlightResultDetail: View {
    let leg: FlightSearch.Leg
    let answer: FlightSearch.Answer
    let add: (Watch.Role) -> Void
    let changeAndAdd: () -> Void
    let open: (UUID) -> Void
    /// Why the last add from here was not saved: said on this page, not
    /// only on the search screen behind it.
    @Binding var failed: String?
    @EnvironmentObject private var list: WatchList

    /// Add it, and read out why when it was not saved: after every try, as
    /// the same words twice are no change to watch for.
    private func tried(_ role: Watch.Role) {
        add(role)
        if let failed { AccessibilityNotification.Announcement(failed).post() }
    }

    var body: some View {
        let mine = FlightScreens.already(leg, in: list.watches)
        List {
            Section { FlightResultCard(leg: leg, answer: answer) }
            Section {
                if let mine {
                    Text(FlightScreens.already)
                    Button("Open") { open(mine.id) }
                } else {
                    ForEach(Watch.Role.allCases, id: \.self) { role in
                        Button(WatchWords.role(role)) { tried(role) }
                            .frame(minHeight: 44)
                            .disabled(list.readOnly)
                    }
                }
            } header: {
                if mine == nil { Text(FlightScreens.addAs) }
            } footer: {
                if mine == nil {
                    VStack(alignment: .leading, spacing: 6) {
                        if let failed { Text(failed).foregroundColor(.red) }
                        Text("Adds it at once. While StratoScan is open it tells you when it is delayed, changes gate or is cancelled, except for Just following.")
                    }
                }
            }
            if mine == nil {
                Section {
                    Button(FlightScreens.changeAndAdd) { changeAndAdd() }
                        .font(.callout)
                        .disabled(list.readOnly)
                } footer: {
                    VStack(alignment: .leading, spacing: 6) {
                        if list.readOnly { Text(WatchWords.newerFile) }
                        Link(WatchWords.credit, destination: URL(string: WatchWords.creditURL)!).font(.caption)
                        Text(WatchWords.notForNavigation).font(.caption2)
                    }
                }
            }
        }
        .navigationTitle(FlightScreens.title(leg))
        .navigationBarTitleDisplayMode(.inline)
        // what an earlier add said belongs to that try, not to this result
        .onAppear { failed = nil }
    }
}

/// "Other airline…": the airlines the app knows, searched on the phone.
private struct OtherAirlinePicker: View {
    let airlines: [FlightSearch.AirlineRef]
    let pick: (FlightSearch.AirlineRef) -> Void
    @Environment(\.dismiss) private var dismiss
    @State private var text = ""

    private var shown: [FlightSearch.AirlineRef] {
        let q = text.trimmingCharacters(in: .whitespaces).lowercased()
        guard !q.isEmpty else { return airlines }
        return airlines.filter { $0.name.lowercased().contains(q) || $0.iata.lowercased() == q || $0.icao.lowercased() == q }
    }

    var body: some View {
        NavigationStack {
            List(shown, id: \.icao) { a in
                Button { pick(a) } label: {
                    LabeledContent(a.name, value: a.iata)
                }
            }
            .searchable(text: $text, placement: .navigationBarDrawer(displayMode: .always), prompt: "Airline")
            .autocorrectionDisabled()
            .navigationTitle("Other airline")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } } }
        }
    }
}
