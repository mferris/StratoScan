import SwiftUI

// "Search" (2026-12-31): the magnifier on the map, with the same three choices,
// words and results as on the radar's own screen (index.html, findHtml), and
// the same on every phone: with a radar or without one, the relay
// maintainer's own or anybody's. Nothing typed is kept.
//
// "Add a flight" in My flights and aircraft is the same search without the
// place (`adding`): there a flight always opens the form, on the map or not.

enum SearchWords {
    static let title = "Search"
    static let place = "A place"
    static let placeNote = "An airport or a city"
    static let aircraft = "An aircraft"
    static let aircraftNote = "By tail number or flight number"
    static let route = "A flight by its route"
    static let routeNote = "From one airport to another"
    static let onRecord = "Flight numbers on record. Some may no longer fly."
    static let onMap = "On the map now. Follow it"
    // "Add a flight": the same, to save one
    static let byNumber = "By its number"
    static let byNumberNote = "Flight number or tail number"
    static let byRoute = "By its route"
    static let onMapAdding = "On the map now"
    static let none = "No flights on record between these two without a stop."
    static let same = "Those are the same airport. Choose two."
    static let noRecords = "The route records can't be read."
    static let looking = "Looking."
    static func more(_ n: Int) -> String { "And \(n) more." }

    // an aircraft, in FlightSearchView
    static let aircraftPlaceholder = "Tail number or flight, such as N12345"
    static let invalid = "That doesn't look like an aircraft or a flight. Type a tail number, such as N12345, or a flight, such as XX 123."
    static let notOnMap = "Not on the map now. Add it as a flight, and the app looks for it."
    static let addFlight = "Add it as a flight"
}

/// The sheet the map's magnifier opens.
struct SearchSheet: View {
    @ObservedObject var viewModel: RadarViewModel
    let close: () -> Void
    /// A place was chosen.
    let go: (Airport) -> Void
    /// One already on the map was chosen: followed there.
    let follow: (_ hex: String) -> Void
    /// One the network sees, wherever it is.
    let showAircraft: (_ item: NetworkFeed.Item) -> Void
    /// A flight was added (its watch's id).
    let added: (_ id: UUID) -> Void

    @State private var path: [SearchPage] = []

    var body: some View {
        NavigationStack(path: $path) {
            SearchChoices(adding: false) { $0 }
                .toolbar { ToolbarItem(placement: .cancellationAction) { Button("Cancel") { close() } } }
                .navigationDestination(for: SearchPage.self) { page in
                    SearchPageView(viewModel: viewModel, page: page, adding: false, open: { path.append($0) }, go: go,
                                   follow: follow, showAircraft: showAircraft, added: added)
                }
        }
    }
}

enum SearchPage: Hashable {
    case place, aircraft, route
    /// The form of "Add a flight", filled in: what was typed or found, and
    /// the airports it was found between, by code.
    case add(String, from: String?, to: String?)
}

/// What to search by: the map's three, or the two of "Add a flight".
/// `value` is the page as the stack it is in has it.
struct SearchChoices<Value: Hashable>: View {
    let adding: Bool
    let value: (SearchPage) -> Value

    var body: some View {
        List {
            if adding {
                choice(SearchWords.byNumber, SearchWords.byNumberNote, .aircraft)
                choice(SearchWords.byRoute, SearchWords.routeNote, .route)
            } else {
                choice(SearchWords.place, SearchWords.placeNote, .place)
                choice(SearchWords.aircraft, SearchWords.aircraftNote, .aircraft)
                choice(SearchWords.route, SearchWords.routeNote, .route)
            }
        }
        .navigationTitle(adding ? WatchWords.addFlight : SearchWords.title)
        .navigationBarTitleDisplayMode(.inline)
    }

    private func choice(_ title: String, _ note: String, _ page: SearchPage) -> some View {
        NavigationLink(value: value(page)) {
            VStack(alignment: .leading, spacing: 2) {
                Text(title)
                Text(note).font(.footnote).foregroundColor(.secondary)
            }
            .frame(minHeight: 44)
        }
    }
}

/// One page of the search, in the map's sheet or in My flights.
struct SearchPageView: View {
    @ObservedObject var viewModel: RadarViewModel
    let page: SearchPage
    let adding: Bool
    /// The next page.
    let open: (SearchPage) -> Void
    var go: (Airport) -> Void = { _ in }
    let follow: (_ hex: String) -> Void
    let showAircraft: (_ item: NetworkFeed.Item) -> Void
    let added: (_ id: UUID) -> Void

    var body: some View {
        switch page {
        case .place:
            GoToView(go: go)
        case .aircraft:
            FlightSearchView(viewModel: viewModel,
                             withoutChecking: { typed, _ in open(.add(typed, from: nil, to: nil)) },
                             changeAndAdd: { _, _, _ in }, added: added,
                             showAircraft: showAircraft, follow: follow, findsAircraft: true, adding: adding)
        case .route:
            RouteSearchView(viewModel: viewModel, adding: adding, follow: follow) { callsign, from, to in
                open(.add(callsign, from: from.code, to: to.code))
            }
        case let .add(typed, from, to):
            WatchFlightForm(viewModel: viewModel, editing: nil, done: {}, startTyped: typed,
                            startEnds: from.flatMap { f in to.map { (f, $0) } }, added: added)
        }
    }
}

/// The flight numbers on record between two airports. Those on the map come
/// first and are followed; any other, and every one when `adding`, opens the
/// form of "Add a flight", filled in.
private struct RouteSearchView: View {
    @ObservedObject var viewModel: RadarViewModel
    let adding: Bool
    let follow: (_ hex: String) -> Void
    let add: (_ callsign: String, _ from: Airport, _ to: Airport) -> Void

    @State private var from: Airport?
    @State private var to: Airport?
    @State private var flights: [String] = []
    @State private var more = 0
    @State private var note = ""
    /// What `flights` was found for: coming back from a form asks nothing.
    @State private var foundFor: String?

    private var asked: String? { from.flatMap { f in to.map { f.id + ">" + $0.id } } }

    var body: some View {
        // where each is now, once for each drawing
        let on = Dictionary(uniqueKeysWithValues: flights.compactMap { cs in viewModel.onMap(callsigns: [cs], tail: nil).map { (cs, $0) } })
        List {
            Section {
                end("From", from) { from = $0 }
                end("To", to) { to = $0 }
            } footer: {
                if !note.isEmpty { Text(note) }
            }
            if !flights.isEmpty {
                Section {
                    ForEach(flights.filter { on[$0] != nil } + flights.filter { on[$0] == nil }, id: \.self) { cs in row(cs, on[cs]) }
                } header: {
                    Text(SearchWords.onRecord).textCase(nil)
                } footer: {
                    if more > 0 { Text(SearchWords.more(more)) }
                }
            }
        }
        .navigationTitle(adding ? SearchWords.byRoute : SearchWords.route)
        .navigationBarTitleDisplayMode(.inline)
        .task(id: asked) { await look() }
    }

    private func end(_ title: String, _ airport: Airport?, _ pick: @escaping (Airport) -> Void) -> some View {
        NavigationLink {
            WatchAirportPicker(title: title + " where?", offersNone: false) { if let a = $0 { pick(a) } }
        } label: {
            LabeledContent(title, value: airport.map(WatchWords.airport) ?? "Choose")
        }
    }

    private func row(_ cs: String, _ hex: String?) -> some View {
        Button {
            if let hex, !adding { follow(hex) } else if let from, let to { add(cs, from, to) }
        } label: {
            VStack(alignment: .leading, spacing: 2) {
                Text(Self.name(cs)).foregroundColor(.primary)
                if hex != nil { Text(adding ? SearchWords.onMapAdding : SearchWords.onMap).font(.footnote).foregroundColor(.secondary) }
            }
            .frame(maxWidth: .infinity, minHeight: 44, alignment: .leading)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityHint(hex != nil && !adding ? "Follows it on the map" : "Opens Add a flight, filled in")
    }

    /// "XXX 123, Example Air", as on the radar.
    private static func name(_ cs: String) -> String {
        let code = String(cs.prefix(3))
        return "\(code) \(cs.dropFirst(3))" + (AirlineTable.byICAO[code].map { ", " + $0.name } ?? "")
    }

    private func look() async {
        guard let from, let to, let asked, asked != foundFor else { return }
        flights = []
        more = 0
        if from.id == to.id { say(SearchWords.same, for: asked); return }
        note = SearchWords.looking
        let (a, b, known) = (from.icao, to.icao, WatchTracker.airlines)
        let found = await Task.detached(priority: .userInitiated) { () -> FlightRoutes.Found? in
            guard let gz = NSDataAsset(name: "FlightRoutes")?.data, let table = FlightRoutes.unpacked(gz) else { return nil }
            return FlightRoutes.listed(a.count == 4 && b.count == 4 ? FlightRoutes.between(a, b, in: table) : [], known: known)
        }.value
        guard !Task.isCancelled else { return }
        flights = found?.callsigns ?? []
        more = found?.more ?? 0
        say(found == nil ? SearchWords.noRecords : flights.isEmpty ? SearchWords.none : "", for: asked)
    }

    private func say(_ words: String, for asked: String) {
        note = words
        foundFor = asked
        AccessibilityNotification.Announcement(words.isEmpty ? FlightScreens.found(flights.count + more) : words).post()
    }
}
