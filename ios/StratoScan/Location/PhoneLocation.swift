import CoreLocation
import UIKit
import Foundation

/// Where this phone is, for the radar's "You" marker and "center on me"
/// (roadmap 2.7, the map part). This class sends it nowhere. With Public
/// network on, an area within about 30 miles of the view's middle (which can
/// be the phone) goes to the relay (NetworkFeed), as the location prompt
/// says (#119).
/// Without a radar the first launch says why before iOS asks (WelcomeView).
@MainActor
final class PhoneLocation: NSObject, ObservableObject, CLLocationManagerDelegate {
    @Published private(set) var coordinate: Coordinate?
    /// The owner said no (or restrictions apply): say so rather than spin.
    @Published private(set) var denied = false
    /// Which way the top of the phone points, in degrees (roadmap 3.4's
    /// compass). True north when iOS knows it, magnetic otherwise.
    @Published private(set) var heading: Double?
    @Published private(set) var headingIsTrue = false
    /// Worse than this many degrees and the compass says it needs calibrating.
    @Published private(set) var headingAccuracy: Double?

    /// "Use my location" in the app's Settings (#211, 2026-12-17), on unless
    /// turned off. Off: nothing here asks iOS or starts, and where the phone
    /// is is forgotten at once. Approach alerts (ApproachReporter) and radar
    /// setup have their own switch and question, and don't go by this one.
    @Published var allowed: Bool = UserDefaults.standard.object(forKey: PhoneLocation.allowedKey) as? Bool ?? true {
        didSet {
            UserDefaults.standard.set(allowed, forKey: Self.allowedKey)
            if allowed { letGo() } else { stop(); coordinate = nil }
        }
    }
    private static let allowedKey = "stratoscan.useMyLocation"
    /// No location is coming, by the app's switch or by iOS's: the map, the
    /// arrow, the Compass and Sky view do without one, and say so (#211).
    var off: Bool { !allowed || denied }
    /// iOS let an earlier yes go while it was in use ("Allow Once" is over,
    /// or "Ask Next Time" was chosen) and has not been asked again: nothing
    /// is running and nothing will come until the owner asks, with the arrow,
    /// say, or the app is opened afresh (#211 review, 2026-12-17).
    @Published private(set) var lapsed = false
    /// No location is on its way, by a no or because nothing is asking.
    var notComing: Bool { off || lapsed || onHold }
    /// The first launch went past the words about location (#242), to "Add a
    /// flight" or with a radar arriving under the question: iOS isn't asked
    /// until the owner does something that needs it (start()). Not a no: `allowed` stays as it was.
    @Published private(set) var held = UserDefaults.standard.object(forKey: PhoneLocation.heldKey) as? Bool ?? false
    static let heldKey = "stratoscan.locationHeld"
    /// Held, and iOS has still not been asked, by anything.
    var onHold: Bool { held && undecided }
    /// The switch in Settings: off while held, so that one tap turns it on
    /// and asks iOS. Otherwise `allowed` and nothing more (#242).
    var inUse: Bool {
        get { allowed && !onHold }
        set { if newValue && onHold { turnOn() } else { allowed = newValue } }
    }

    private let manager = CLLocationManager()
    private var started = false
    /// Updates were really begun, which a prompt still up is not: whether a
    /// fix ever came says nothing (none does in an airliner, #211 review).
    private var updating = false

    /// The app has just opened and the first fix is awaited, for the header
    /// (#236, 2026-12-23). Never for longer than `lookS`.
    @Published private(set) var looking = false
    private var lookTask: Task<Void, Never>?
    private var isAway: ((Coordinate) -> Bool)?
    static let lookS: TimeInterval = 30

    /// iOS has not asked yet: the first launch explains first (#119).
    var undecided: Bool { manager.authorizationStatus == .notDetermined }

    override init() {
        super.init()
        manager.delegate = self
        // A street's worth is plenty for "which side of the house", and far
        // kinder to the battery than best-for-navigation.
        manager.desiredAccuracy = kCLLocationAccuracyNearestTenMeters
        manager.distanceFilter = 20
    }

    func hold() {
        guard undecided, !started, !held else { return }
        UserDefaults.standard.set(true, forKey: Self.heldKey)
        held = true
    }
    private func letGo() {
        guard held else { return }
        UserDefaults.standard.removeObject(forKey: Self.heldKey)
        held = false
    }

    /// The app would like the location, and nobody asked for it just now:
    /// not while it is held (#242).
    func startByItself() {
        if !onHold { start() }
    }

    /// Someone did something that needs it (or startByItself): asks iOS if
    /// it has not been asked.
    func start() {
        if allowed { letGo() }
        guard allowed, !started else { return }
        started = true
        if lapsed { lapsed = false }
        switch manager.authorizationStatus {
        case .notDetermined: manager.requestWhenInUseAuthorization()
        case .denied, .restricted: denied = true
        default: run()
        }
    }
    private func run() {
        updating = true
        manager.startUpdatingLocation()
    }

    /// The app has opened with a radar: is the phone away from it (#236)?
    /// iOS's last fix says so at once when it is recent, else the first to
    /// come. Never asks iOS's question. Away, the location goes on as after
    /// start(); at home it stops again, and nothing is kept. Running already
    /// (since an earlier opening), it is asked afresh: what it has may be old.
    func look(isAway away: @escaping (Coordinate) -> Bool) {
        guard allowed, !looking, authorized else { return }
        isAway = away
        looking = true
        if let l = manager.location, Self.recent(l) { looked(Self.place(l)); return }
        // iOS says nothing to a second start on its own while the phone is still
        if started { manager.stopUpdatingLocation() }
        manager.startUpdatingLocation()
        lookTask = Task { [weak self] in
            try? await Task.sleep(for: .seconds(Self.lookS))
            if !Task.isCancelled { self?.endLook() }
        }
    }

    func endLook() {
        guard looking else { return }
        looking = false
        isAway = nil
        lookTask?.cancel()
        if !started { manager.stopUpdatingLocation() }
    }

    private func looked(_ c: Coordinate) {
        let away = isAway?(c) ?? false
        if away, authorized { start(); coordinate = c }
        endLook()
    }

    private var authorized: Bool { [.authorizedWhenInUse, .authorizedAlways].contains(manager.authorizationStatus) }
    /// Good enough to tell away from home: iOS's last one can be from before
    /// a flight, or miles out.
    nonisolated private static func recent(_ l: CLLocation) -> Bool {
        l.timestamp.timeIntervalSinceNow > -300 && l.horizontalAccuracy >= 0 && l.horizontalAccuracy < 20_000
    }
    nonisolated private static func place(_ l: CLLocation) -> Coordinate {
        Coordinate(lat: l.coordinate.latitude, lon: l.coordinate.longitude)
    }

    func stop() {
        endLook()
        started = false
        updating = false
        if lapsed { lapsed = false }
        manager.stopUpdatingLocation()
    }

    /// The owner asks for it: the arrow's offer, and the Compass's and Sky
    /// view's (#211). iOS's own no can only be changed in iOS's Settings.
    func turnOn() {
        allowed = true
        // in either case: allowed there, it starts by itself on the way back
        // (it didn't, with the app's own switch off too, #211 review)
        start()
        if denied, let url = URL(string: UIApplication.openSettingsURLString) { UIApplication.shared.open(url) }
    }

    /// The heading is the compass's, not where the phone is: with the
    /// location off the Compass still aims from the radar.
    func startHeading() {
        start()
        guard CLLocationManager.headingAvailable() else { return }
        manager.headingFilter = 1
        manager.startUpdatingHeading()
    }

    func stopHeading() {
        manager.stopUpdatingHeading()
        #if compiler(>=6.4)      // Xcode 27; GitHub's security scan builds with 26 (#228)
        if #available(iOS 27.0, *) { manager.headingBody = nil }   // it holds the view
        #endif
    }

    /// Measure the heading from the Compass's own screen (#101, BodyAnchor):
    /// on iOS 27 "ahead" is then the top of that screen, which on the iPhone
    /// Duo unfolded and turned sideways is no longer the top of the phone.
    func measureHeading(from view: UIView) {
        #if compiler(>=6.4)      // Xcode 27; GitHub's security scan builds with 26 (#228)
        guard #available(iOS 27.0, *) else { return }
        if manager.headingBody !== view { manager.headingBody = view }
        #endif
    }

    nonisolated func locationManager(_ m: CLLocationManager, didUpdateHeading h: CLHeading) {
        let isTrue = h.trueHeading >= 0
        let value = isTrue ? h.trueHeading : h.magneticHeading
        let accuracy = h.headingAccuracy
        Task { @MainActor in
            heading = value
            headingIsTrue = isTrue
            headingAccuracy = accuracy >= 0 ? accuracy : nil
        }
    }

    nonisolated func locationManagerDidChangeAuthorization(_ m: CLLocationManager) {
        let status = m.authorizationStatus
        Task { @MainActor in
            // asked elsewhere, by a radar's setup say: nothing left to hold
            if status != .notDetermined { letGo() }
            switch status {
            case .authorizedWhenInUse, .authorizedAlways:
                if denied { denied = false }
                // allowed for good after it lapsed: it goes on
                if lapsed { lapsed = false; started = true }
                if started { run() }
            case .denied, .restricted:
                endLook()
                // Turned off in iOS's Settings while the app was away: the
                // last place it knew is not kept in use (#211, 2026-12-17).
                if !denied { denied = true }
                updating = false
                if lapsed { lapsed = false }
                if coordinate != nil { coordinate = nil }
            default:
                endLook()
                // "Allow Once" over, or "Ask Next Time" chosen in iOS's
                // Settings: nothing is coming until the owner, or the next
                // launch, asks again (#211). It went by a fix having come,
                // and without one the arrow was dead (review, 2026-12-17).
                // Not the first launch, with iOS's question still up.
                if started, denied || coordinate != nil || updating {
                    started = false
                    updating = false
                    lapsed = true       // before the coordinate goes: no wait for another
                }
                if denied { denied = false }
                if coordinate != nil { coordinate = nil }
            }
        }
    }

    nonisolated func locationManager(_ m: CLLocationManager, didUpdateLocations locations: [CLLocation]) {
        guard let l = locations.last else { return }
        let c = Self.place(l), recent = Self.recent(l)
        // one still on its way when the switch went off is not used (#211)
        Task { @MainActor in
            // iOS begins with the last one it had, however old: not where the
            // phone is as the app opens (#236)
            guard allowed, !denied, recent || !looking else { return }
            if started { coordinate = c; endLook() } else if looking { looked(c) }
        }
    }

    nonisolated func locationManager(_ m: CLLocationManager, didFailWithError error: Error) {}
}

// ---- places without a location (#211, 2026-12-17) ---------------------------
// Here, and not in files of their own, so the Xcode project is unchanged.

/// Somewhere the map can be put, and what to call it.
struct Place: Equatable {
    let coordinate: Coordinate
    /// "Paris (CDG)", "near Raleigh/Durham"; nil with nothing near.
    var name: String?
}

/// One airport of the app's list.
struct Airport: Equatable, Identifiable {
    let iata: String
    let icao: String
    let name: String
    let city: String
    let state: String
    let country: String
    let coordinate: Coordinate
    let large: Bool
    /// The one its city's name means first, of several as large.
    var main = false
    /// What people call the place, where that isn't `city` ("Athens", not
    /// Spata-Artemida), and other names it is found by (scripts/app-airports.py).
    var known = ""
    var also: [String] = []

    var id: String { iata + "/" + icao }
    var code: String { iata.isEmpty ? icao : iata }
    /// The city as people know it, without its district: "Paris
    /// (Roissy-en-France, Val-d'Oise)" is Paris. Some have no city: the
    /// airport's own name then.
    var shortCity: String {
        if !known.isEmpty { return known }
        let c = city.prefix { $0 != "(" && $0 != "," }.trimmingCharacters(in: .whitespaces)
        return c.isEmpty ? name : c
    }
    var place: Place { Place(coordinate: coordinate, name: "\(shortCity) (\(code))") }
}

/// The airports the app knows (OurAirports, public domain), from its own
/// asset: searched on the phone, with no network (#211). The asset is cut
/// from deploy/airports.json by scripts/app-airports.py.
enum AirportTable {
    static let all: [Airport] = parse(NSDataAsset(name: "Airports")?.data ?? Data())

    static func parse(_ data: Data) -> [Airport] {
        String(decoding: data, as: UTF8.self).split(separator: "\n").compactMap { line in
            guard !line.hasPrefix("#") else { return nil }
            let f = line.split(separator: "\t", omittingEmptySubsequences: false).map(String.init)
            guard f.count == 11, let lat = Double(f[6]), let lon = Double(f[7]) else { return nil }
            return Airport(iata: f[0], icao: f[1], name: f[2], city: f[3], state: f[4], country: f[5],
                           coordinate: Coordinate(lat: lat, lon: lon), large: f[8] != "M", main: f[8] == "C",
                           known: f[9], also: f[10].split(separator: "/").map(String.init))
        }
    }

    /// Lower case, without accents, its words a space apart: "São Paulo",
    /// "sao paulo" and "SAO  PAULO" are one. A few letters are not a plain
    /// one with an accent to iOS, and are spelled out; an apostrophe is
    /// dropped, so "ohare" finds O'Hare.
    static func fold(_ s: String) -> String {
        var t = s.folding(options: [.caseInsensitive, .diacriticInsensitive, .widthInsensitive], locale: Locale(identifier: "en_US_POSIX"))
        for (a, b) in [("ø", "o"), ("ł", "l"), ("đ", "d"), ("ð", "d"), ("ı", "i"), ("ß", "ss"), ("æ", "ae"), ("œ", "oe"), ("þ", "th"),
                       ("'", ""), ("\u{2019}", ""), ("\u{2018}", "")] where t.contains(a) {
            t = t.replacingOccurrences(of: a, with: b)
        }
        return t.split { !$0.isLetter && !$0.isNumber }.joined(separator: " ")
    }

    /// The words people write two ways, both found.
    private static let twoWays = ["saint": "st", "st": "saint", "fort": "ft", "ft": "fort", "mount": "mt", "mt": "mount"]
    private static func ways(_ folded: String) -> [String] {
        let words = folded.split(separator: " ").map(String.init)
        guard words.contains(where: { twoWays[$0] != nil }) else { return [folded] }
        return [folded, words.map { twoWays[$0] ?? $0 }.joined(separator: " ")]
    }

    private struct Entry {
        let airport: Airport
        let iata: String, icao: String, label: String
        /// The city's names: as people know it, as the list has it, and others.
        let cities: [String]
        let names: [String]
        /// Every word of those and its codes.
        let words: [Substring]
        /// Its state's and its country's, in English and in the phone's
        /// language: a match that needs these comes after those that don't
        /// ("roma" found Romania, 2026-12-17).
        let wide: [Substring]
    }
    private static let index: [Entry] = {
        var countries: [String: String] = [:]
        func country(_ code: String) -> String {
            if let c = countries[code] { return c }
            let names = [Locale(identifier: "en_US"), Locale.current].compactMap { $0.localizedString(forRegionCode: code) }
            let c = fold(names.joined(separator: " "))
            countries[code] = c
            return c
        }
        return all.map { a in
            let label = fold(a.shortCity), iata = a.iata.lowercased(), icao = a.icao.lowercased()
            let cities = ([a.shortCity, a.city] + a.also).map(fold).filter { !$0.isEmpty }.flatMap(ways), names = ways(fold(a.name))
            return Entry(airport: a, iata: iata, icao: icao, label: label, cities: cities, names: names,
                         words: (cities + names + [iata, icao]).joined(separator: " ").split(separator: " "),
                         wide: (fold(a.state) + " " + country(a.country)).split(separator: " "))
        }
    }()

    /// Airports by code, name or city, under any name the city goes by. An
    /// exact code first; then those whose city, name or code it is, large
    /// before medium, and among those the city asked for, a city or a name
    /// that begins so, a code that does, and the rest, whose words all do;
    /// last, those it takes the state or the country to find. Of one city's,
    /// its main one first: the Search key goes to the top one.
    static func search(_ text: String, limit: Int = 40) -> [Airport] {
        let q = fold(text)
        guard q.count >= 2 else { return [] }
        let asked = q.split(separator: " ")
        func rank(_ e: Entry) -> (Int, Int, Int)? {
            if e.iata == q { return (0, 0, 0) }
            if e.icao == q { return (0, 0, 1) }
            let size = e.airport.large ? 0 : 1
            if e.cities.contains(q) { return (1, size, 0) }
            if e.cities.contains(where: { $0.hasPrefix(q) }) { return (1, size, 1) }
            if e.names.contains(where: { $0.hasPrefix(q) }) { return (1, size, 2) }
            if e.iata.hasPrefix(q) || e.icao.hasPrefix(q) { return (1, size, 3) }
            let rest = asked.filter { a in !e.words.contains { $0.hasPrefix(a) } }
            if rest.isEmpty { return (1, size, 4) }
            return rest.allSatisfy { a in e.wide.contains { $0.hasPrefix(a) } } ? (2, size, 0) : nil
        }
        return index.compactMap { e in rank(e).map { (e, $0) } }
            .sorted { a, b in
                if a.1 != b.1 { return a.1 < b.1 }
                let x = a.0.airport, y = b.0.airport
                if x.main != y.main { return x.main }
                return a.0.label != b.0.label ? a.0.label < b.0.label : x.code < y.code
            }
            .prefix(limit).map(\.0.airport)
    }

    /// The airport with this code, IATA or ICAO, in either case (#162).
    static func byCode(_ code: String) -> Airport? {
        let c = code.trimmingCharacters(in: .whitespaces).uppercased()
        guard c.count == 3 || c.count == 4 else { return nil }
        return codes[c]
    }
    private static let codes: [String: Airport] = {
        var found: [String: Airport] = [:]
        // an IATA code wins over another airport's ICAO code that reads the same
        for a in all where !a.icao.isEmpty && found[a.icao] == nil { found[a.icao] = a }
        for a in all where !a.iata.isEmpty { found[a.iata] = a }
        return found
    }()

    /// The airport nearest `c`, no further than `nm`.
    static func nearest(_ c: Coordinate, within nm: Double) -> Airport? {
        all.lazy.map { ($0, Geo.haversineBearingRange(lat1: c.lat, lon1: c.lon, lat2: $0.coordinate.lat, lon2: $0.coordinate.lon).range) }
            .filter { $0.1 <= nm }.min { $0.1 < $1.1 }?.0
    }
}

/// Where the map opens with no radar and no location (#211, 2026-12-17): the
/// last place it was at, as kept on this phone, or on a first launch a large
/// airport worked out here from the phone's time zone and region. Neither is
/// where the phone is, and the screen says so.
enum StartPlaces {
    static let key = "stratoscan.lastPlace"

    /// To a tenth of a degree, about 6 nm: never an exact spot.
    static func coarse(_ c: Coordinate) -> Coordinate {
        Coordinate(lat: (c.lat * 10).rounded() / 10 + 0, lon: (c.lon * 10).rounded() / 10 + 0)
    }
    private static func text(_ c: Coordinate) -> String {
        String(format: "%.1f,%.1f", locale: Locale(identifier: "en_US_POSIX"), c.lat, c.lon)
    }

    /// Kept in the app's own settings on this phone, and sent nowhere.
    static func keep(_ c: Coordinate) {
        let r = coarse(c)
        guard r.lat.isFinite, r.lon.isFinite, r != Coordinate(lat: 0, lon: 0) else { return }
        if UserDefaults.standard.string(forKey: key) != text(r) { UserDefaults.standard.set(text(r), forKey: key) }
    }
    static var kept: Coordinate? {
        let f = (UserDefaults.standard.string(forKey: key) ?? "").split(separator: ",").compactMap { Double($0) }
        guard f.count == 2, abs(f[0]) <= 85, abs(f[1]) <= 180, f[0] != 0 || f[1] != 0 else { return nil }
        return coarse(Coordinate(lat: f[0], lon: f[1]))
    }

    /// `kept`: the place kept on the phone, unless the caller noted it before
    /// a newer one took its turn.
    static func now(kept: Coordinate? = StartPlaces.kept) -> Place {
        if let k = kept { return Place(coordinate: k, name: AirportTable.nearest(k, within: 40).map { "near " + $0.shortCity }) }
        return first(zone: .current, region: Locale.current.region?.identifier)
    }

    /// A first launch: the airport of the time zone's city, else a large one
    /// in the region's country, else a large one at the time zone's longitude.
    static func first(zone: TimeZone, region: String?, airports: [Airport] = AirportTable.all) -> Place {
        func coded(_ code: String) -> Airport? { airports.first { $0.iata == code } }
        if let code = zoneAirports[zone.identifier], let a = coded(code) { return a.place }
        // where the zone's clock puts it, summer time aside
        let lon = (Double(zone.secondsFromGMT()) - zone.daylightSavingTimeOffset()) / 240
        func off(_ a: Airport) -> Double { abs(Geo.bearingDelta(from: lon, to: a.coordinate.lon)) }
        func better(_ a: Airport, _ b: Airport) -> Bool {
            if a.large != b.large { return a.large }
            if (a.country == region) != (b.country == region) { return a.country == region }
            return off(a) != off(b) ? off(a) < off(b) : a.code < b.code
        }
        // "Europe/Paris", "America/Argentina/Cordoba": the last part is a city
        if zone.identifier.contains("/"), let last = zone.identifier.split(separator: "/").last {
            let city = AirportTable.fold(String(last))
            let there = airports.filter { a in
                guard !city.isEmpty, off(a) < 50 else { return false }
                return [a.shortCity, a.city].map(AirportTable.fold).contains { $0 == city || $0.hasPrefix(city + " ") }
            }
            // the city's main one: Rome's is Fiumicino, not Ciampino
            if let a = there.min(by: { $0.main != $1.main ? $0.main : better($0, $1) }) { return a.place }
        }
        if let region, let a = airports.filter({ $0.country == region }).min(by: better) { return a.place }
        let hubs = ["HNL", "ANC", "LAX", "DEN", "ORD", "JFK", "GRU", "LHR", "FRA", "DXB", "DEL", "SIN", "HND", "SYD", "AKL"].compactMap(coded)
        return hubs.min { off($0) < off($1) }?.place
            // with no list at all (it is in the app; this never happens): London
            ?? Place(coordinate: Coordinate(lat: 51.471, lon: -0.462), name: "London (LHR)")
    }

    /// Time zones whose city is not how the list names its airport's, or has
    /// several airports as large: which one. The test checks each is there.
    static let zoneAirports: [String: String] = [
        "America/New_York": "JFK", "US/Eastern": "JFK", "America/Chicago": "ORD", "US/Central": "ORD",
        "US/Mountain": "DEN", "US/Pacific": "LAX", "Europe/London": "LHR", "America/Sao_Paulo": "GRU",
        "Asia/Seoul": "ICN", "Asia/Shanghai": "PVG", "Europe/Moscow": "SVO", "America/Santiago": "SCL",
        "America/Argentina/Buenos_Aires": "EZE", "America/Buenos_Aires": "EZE",
        "Asia/Kolkata": "DEL", "Asia/Calcutta": "DEL", "Asia/Saigon": "SGN", "Asia/Katmandu": "KTM", "Asia/Rangoon": "RGN",
        "Asia/Kuala_Lumpur": "KUL", "Asia/Jerusalem": "TLV", "Asia/Bahrain": "BAH", "Asia/Qatar": "DOH", "Asia/Brunei": "BWN",
        "Asia/Nicosia": "LCA", "Asia/Macau": "MFM", "Asia/Vladivostok": "VVO", "Asia/Thimphu": "PBH",
        "Europe/Athens": "ATH", "Europe/Brussels": "BRU", "Europe/Zagreb": "ZAG",
        "Europe/Ljubljana": "LJU", "Europe/Malta": "MLA", "Europe/Skopje": "SKP", "Europe/Monaco": "NCE", "Europe/Vaduz": "ZRH",
        // the list has none in Ukraine: the nearest large city's
        "Europe/Kyiv": "WAW", "Europe/Kiev": "WAW",
        "Europe/Vatican": "FCO", "Europe/San_Marino": "FCO", "Europe/Andorra": "BCN", "Europe/Jersey": "JER",
        "Europe/Guernsey": "GCI", "Europe/Isle_of_Man": "IOM",
        "America/Puerto_Rico": "SJU", "America/Costa_Rica": "SJO", "America/Caracas": "CCS", "America/Jamaica": "KIN",
        "America/Montevideo": "MVD", "America/Barbados": "BGI", "America/Cayman": "GCM", "America/Curacao": "CUR",
        "America/Aruba": "AUA", "America/Martinique": "FDF", "America/Guadeloupe": "PTP", "America/St_Johns": "YYT",
        "America/Antigua": "ANU", "America/St_Lucia": "UVF", "America/St_Thomas": "STT", "America/Cayenne": "CAY",
        "Africa/Kampala": "EBB", "Africa/Ndjamena": "NDJ", "Atlantic/Canary": "LPA", "Atlantic/Madeira": "FNC",
        "Atlantic/Azores": "PDL", "Atlantic/Bermuda": "BDA", "Atlantic/Faroe": "FAE", "Atlantic/Cape_Verde": "RAI",
        "Indian/Mauritius": "MRU", "Indian/Reunion": "RUN", "Indian/Maldives": "MLE", "Indian/Mahe": "SEZ",
        "Pacific/Fiji": "NAN", "Pacific/Guam": "GUM", "Pacific/Tahiti": "PPT", "Pacific/Saipan": "SPN",
    ]
}
