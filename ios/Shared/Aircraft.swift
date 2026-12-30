import Foundation

/// readsb reports altitude as either a number (feet) or the literal string
/// "ground" — mirrors the `alt === 'ground' ? 'ground' : ...` check in the
/// web version's normalizeAircraft().
enum Altitude: Equatable {
    case feet(Double)
    case ground
    case unknown

    var isGround: Bool { self == .ground }

    var feetValue: Double? {
        if case .feet(let v) = self { return v }
        return nil
    }
}

/// A build for other people (TestFlight, the App Store), #125: PUBLIC_BUILD,
/// set for every target's Release build in project.yml, never a setting a
/// person can flip. It leaves out aircraft whose operators asked to be hidden
/// (the FAA's LADD list, 8, or a privacy address, PIA, 4) and names no owner
/// or notable person. A debug build shows what the radar's own screen does.
enum PublicBuild {
    #if PUBLIC_BUILD
    static let isOn = true
    #else
    static let isOn = false
    #endif

    private static let hiddenMask = 12      // PIA and LADD, as the radar's own rule
    private static let lock = NSLock()
    /// Every address any answer has said is hidden, while the app runs: the
    /// radar and the network don't always both know. In memory only.
    private static var hidden: Set<String> = []

    /// Takes note of an answer's flags, and says whether the aircraft is left
    /// out. One nobody has flagged is shown: no flags at all (an older radar,
    /// or one with no database) is not the same as asked to be hidden.
    static func leavesOut(_ hex: String, dbFlags: Int?) -> Bool {
        guard isOn else { return false }
        let h = hex.lowercased()
        return lock.withLock {
            if ((dbFlags ?? 0) & hiddenMask) != 0 { hidden.insert(h) }
            return hidden.contains(h)
        }
    }

    static func isKnownHidden(_ hex: String) -> Bool { leavesOut(hex, dbFlags: nil) }

    /// Every list of aircraft the app takes in goes through here, before
    /// anything is drawn, counted or kept.
    static func shown(_ list: [RawAircraft]) -> [RawAircraft] {
        isOn ? list.filter { !leavesOut($0.hex, dbFlags: $0.dbFlags) } : list
    }
}

struct AircraftFeedResponse: Decodable {
    let aircraft: [RawAircraft]
    let now: Double?
    /// When the receiver last wrote its list, by the radar's clock, as `now`
    /// is (core feeds since 2026-11-15; nil from an older radar, or when the
    /// list couldn't be read).
    var heardAt: Double? = nil
    /// Only from the core feed (/api/aircraft): the 20 nm ring's counts,
    /// worked out on the radar exactly as the kiosk counts. Not in a public
    /// build, whose list is shorter: it counts what it shows.
    var counts: FeedCounts? = nil

    init(aircraft: [RawAircraft], now: Double?) {
        self.aircraft = PublicBuild.shown(aircraft)
        self.now = now
    }

    private enum CodingKeys: String, CodingKey { case aircraft, now, heardAt, counts }
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        self.init(aircraft: try c.decode([RawAircraft].self, forKey: .aircraft), now: try c.decodeIfPresent(Double.self, forKey: .now))
        heardAt = try c.decodeIfPresent(Double.self, forKey: .heardAt)
        counts = PublicBuild.isOn ? nil : try c.decodeIfPresent(FeedCounts.self, forKey: .counts)
    }
}

// ---- The core feed's labels (roadmap 1.8 / 2.8) -----------------------------
// /api/aircraft carries these alongside readsb's fields, worked out once on
// the radar (deploy/labels.py) so the app, the kiosk and the alerts label an
// aircraft the same way. From plain aircraft.json they are all nil and the
// app labels for itself, as before.
struct FeedCounts: Decodable { let heard: Int?; let notHeard: Int? }
struct FeedOperator: Decodable { let kind: String; let label: String; let color: String }
/// A route as the core feed sends it: `text` is every stop's city joined with
/// " → " (all a radar from before 2026-12 sends); `codes` and `stops` came
/// with #118, so compact places can show "ATL → RDU" and the details
/// "Atlanta (ATL) → Raleigh/Durham (RDU)". Either may be missing.
struct FeedRoute: Decodable {
    let text: String
    let plausible: Bool?
    let codes: String?
    let stops: [FeedRouteStop]?

    init(text: String, plausible: Bool?, codes: String? = nil, stops: [FeedRouteStop]? = nil) {
        self.text = text; self.plausible = plausible; self.codes = codes; self.stops = stops
    }

    private enum CodingKeys: String, CodingKey { case text, plausible, codes, stops }
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        text = try c.decode(String.self, forKey: .text)
        plausible = try? c.decodeIfPresent(Bool.self, forKey: .plausible)
        // The newer fields are extras: one that doesn't parse costs only
        // itself, never the route's text.
        codes = try? c.decodeIfPresent(String.self, forKey: .codes)
        stops = try? c.decodeIfPresent([FeedRouteStop].self, forKey: .stops)
    }
}
/// One stop: its IATA code (else ICAO), its city and the airport's name, and
/// where the airport is when the sender said (#162). Nothing shown reads the
/// position; a flight being watched is looked for by it.
struct FeedRouteStop: Decodable {
    let code: String?; let city: String?; let name: String?
    var lat: Double? = nil
    var lon: Double? = nil

    init(code: String?, city: String?, name: String?, lat: Double? = nil, lon: Double? = nil) {
        self.code = code; self.city = city; self.name = name; self.lat = lat; self.lon = lon
    }

    private enum CodingKeys: String, CodingKey { case code, city, name, lat, lon }
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        code = try c.decodeIfPresent(String.self, forKey: .code)
        city = try c.decodeIfPresent(String.self, forKey: .city)
        name = try c.decodeIfPresent(String.self, forKey: .name)
        // An extra: a position that doesn't parse costs only itself.
        lat = (try? c.decodeIfPresent(Double.self, forKey: .lat)) ?? nil
        lon = (try? c.decodeIfPresent(Double.self, forKey: .lon)) ?? nil
    }
}
/// The type as the core feed sends it: the ICAO type code, its name, and
/// its ICAO Doc 8643 description (L2J: land, two engines, jet). `wtc`, the
/// wake class, is read when a feed sends it (none does yet).
struct FeedType: Decodable { let code: String?; let name: String?; let desc: String?; var wtc: String? = nil }
struct FeedOwner: Decodable { let name: String; let country: String? }
/// Why an aircraft is notable, worked out on the radar (labels.rare_reason):
/// kind "notable" (plane-alert-db), "military", "type" or "first". Never a
/// person's name: the feed is public (#77).
///
/// `group` is the id of its group in the shared table
/// (shared/notable-groups.json; nil for an ungrouped category), and
/// `isPrivate` marks the categories that are shown in the details and never
/// alerted on or watched (#155). Both are nil from a radar older than the
/// groups.
struct FeedRare: Decodable {
    let kind: String
    let label: String
    let operatorName: String?
    let group: String?
    let isPrivate: Bool?

    init(kind: String, label: String, operatorName: String? = nil, group: String? = nil, isPrivate: Bool? = nil) {
        self.kind = kind; self.label = label; self.operatorName = operatorName
        self.group = group; self.isPrivate = isPrivate
    }

    private enum CodingKeys: String, CodingKey {
        case kind, label, group
        case operatorName = "operator"
        case isPrivate = "private"
    }
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        kind = try c.decode(String.self, forKey: .kind)
        label = try c.decode(String.self, forKey: .label)
        // The category only in a public build: a listing's operator can be a person.
        operatorName = PublicBuild.isOn ? nil : try c.decodeIfPresent(String.self, forKey: .operatorName)
        // The newer fields are extras: one that doesn't parse costs only
        // itself, never the reason.
        group = (try? c.decodeIfPresent(String.self, forKey: .group)) ?? nil
        isPrivate = (try? c.decodeIfPresent(Bool.self, forKey: .isPrivate)) ?? nil
    }
}
/// Its listing in plane-alert-db, as the core feed sends it: the upstream
/// category and the radar's label for it. Never a person's name.
struct FeedNotable: Decodable { let category: String?; let label: String? }
/// How many times this radar has picked it up, and how many came within
/// the nearby-alert radius (the sighting store's counts, #77).
/// `nearby` is nil on the radar's public address, which leaves out what is
/// measured from the antenna's exact spot (security review 2026-10-26).
struct FeedSightings: Decodable { let total: Int; let nearby: Int? }

/// Raw shape of one entry in aircraft.json, decoded permissively — most
/// fields are optional since readsb omits whatever it hasn't received yet.
struct RawAircraft: Decodable {
    let hex: String
    let flight: String?
    let lat: Double?
    let lon: Double?
    let altBaro: Altitude?
    let altGeom: Altitude?
    let gs: Double?
    let track: Double?
    let trueHeading: Double?
    let magHeading: Double?
    let calcTrack: Double?
    let rDst: Double?
    let rDir: Double?
    /// Seconds since this position was heard, as of the answer it came in:
    /// "seen_pos", or "seenPos" from the core feed (read since 2026-12-11).
    let seenPos: Double?
    // Core feed only; see FeedOperator above.
    let source: String?          // "antenna" or "network"
    let feedOperator: FeedOperator?
    let feedRoute: FeedRoute?
    let feedType: FeedType?
    let reg: String?
    let owner: FeedOwner?
    // Shown in the details view and on the tags as the kiosk shows them (#77).
    let squawk: String?
    let vrate: Double?
    let band: String?             // "1090", "978" or "978 via 1090"
    let rare: FeedRare?
    let sightings: FeedSightings?
    /// The aircraft database's flags as the radar (or the relay, for the
    /// network's aircraft) gives them: 4 is a privacy address (PIA), 8 the
    /// FAA's limited-data list (LADD). Either hides the aircraft from
    /// notable reasons, alerts, watches and Follow (#152). Nil from a radar
    /// older than the flags, which hides nothing.
    let dbFlags: Int?
    let notable: FeedNotable?
    /// The ADS-B emitter category, A0..D7 (A3 large, A7 rotorcraft, B1
    /// glider...), from readsb, the core feed or the relay. Only the drawn
    /// outline reads it (#216). Nil when missing or not of that shape.
    let category: String?

    var isNetwork: Bool { source == "network" }

    enum CodingKeys: String, CodingKey {
        case hex, flight, lat, lon, gs, track, source, reg, owner, alt
        case squawk, vrate, band, rare, sightings, dbFlags, notable, category
        case baroRate = "baro_rate"
        case geomRate = "geom_rate"
        case feedOperator = "operator"
        case feedRoute = "route"
        case feedType = "type"
        case altBaro = "alt_baro"
        case altGeom = "alt_geom"
        case trueHeading = "true_heading"
        case magHeading = "mag_heading"
        case calcTrack = "calc_track"
        case rDst = "r_dst"
        case rDir = "r_dir"
        case seenPos = "seen_pos"
        case feedSeenPos = "seenPos"
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        hex = try c.decode(String.self, forKey: .hex)
        flight = try c.decodeIfPresent(String.self, forKey: .flight)
        lat = try c.decodeIfPresent(Double.self, forKey: .lat)
        lon = try c.decodeIfPresent(Double.self, forKey: .lon)
        gs = try c.decodeIfPresent(Double.self, forKey: .gs)
        track = try c.decodeIfPresent(Double.self, forKey: .track)
        trueHeading = try c.decodeIfPresent(Double.self, forKey: .trueHeading)
        magHeading = try c.decodeIfPresent(Double.self, forKey: .magHeading)
        calcTrack = try c.decodeIfPresent(Double.self, forKey: .calcTrack)
        rDst = try c.decodeIfPresent(Double.self, forKey: .rDst)
        rDir = try c.decodeIfPresent(Double.self, forKey: .rDir)
        seenPos = (try? c.decodeIfPresent(Double.self, forKey: .seenPos)) ?? (try? c.decodeIfPresent(Double.self, forKey: .feedSeenPos))
        altBaro = try Self.decodeAltitude(c, .altBaro) ?? Self.decodeAltitude(c, .alt)   // the core feed says "alt"
        altGeom = try Self.decodeAltitude(c, .altGeom)
        source = try? c.decodeIfPresent(String.self, forKey: .source)
        feedOperator = try? c.decodeIfPresent(FeedOperator.self, forKey: .feedOperator)
        feedRoute = try? c.decodeIfPresent(FeedRoute.self, forKey: .feedRoute)
        feedType = try? c.decodeIfPresent(FeedType.self, forKey: .feedType)   // readsb's "type" is a string: nil
        reg = try? c.decodeIfPresent(String.self, forKey: .reg)
        owner = PublicBuild.isOn ? nil : try? c.decodeIfPresent(FeedOwner.self, forKey: .owner)
        squawk = try? c.decodeIfPresent(String.self, forKey: .squawk)
        // The core feed says "vrate"; plain aircraft.json, baro_rate or geom_rate.
        vrate = (try? c.decodeIfPresent(Double.self, forKey: .vrate)) ?? (try? c.decodeIfPresent(Double.self, forKey: .baroRate))
            ?? (try? c.decodeIfPresent(Double.self, forKey: .geomRate)) ?? nil
        band = try? c.decodeIfPresent(String.self, forKey: .band)
        rare = try? c.decodeIfPresent(FeedRare.self, forKey: .rare)
        sightings = try? c.decodeIfPresent(FeedSightings.self, forKey: .sightings)
        dbFlags = (try? c.decodeIfPresent(Int.self, forKey: .dbFlags)) ?? nil
        notable = try? c.decodeIfPresent(FeedNotable.self, forKey: .notable)
        category = ((try? c.decodeIfPresent(String.self, forKey: .category)) ?? nil)
            .flatMap { $0.range(of: #"^[A-D][0-7]$"#, options: .regularExpression) != nil ? $0 : nil }
    }

    private static func decodeAltitude(_ c: KeyedDecodingContainer<CodingKeys>, _ key: CodingKeys) throws -> Altitude? {
        if let v = try? c.decodeIfPresent(Double.self, forKey: key) {
            return .feet(v)
        }
        if let s = try? c.decodeIfPresent(String.self, forKey: key), s == "ground" {
            return .ground
        }
        return nil
    }
}

struct ReceiverResponse: Decodable {
    let lat: Double?
    let lon: Double?
}

// ---- What an aircraft looks like when there is no photo of it (#216) --------

/// The kinds of drawn outline, as named in shared/aircraft-outlines.json.
enum AircraftKind: String, CaseIterable {
    case singlePiston = "single_piston"
    case twinPiston = "twin_piston"
    case turboprop
    case businessJet = "business_jet"
    case airlinerNarrow = "airliner_narrow"
    case airlinerWide = "airliner_wide"
    case militaryJet = "military_jet"
    case helicopter
    case glider
    case balloon
    case drone
    case unknown
}

/// Which outline an aircraft gets, the same rule as the radar's screen,
/// held to tests/fixtures/aircraft-kinds.json (the rows are listed in
/// tests/test_aircraft_outlines.py). The rows are tried in order and the
/// first that matches wins. `desc` is the ICAO Doc 8643 description (L2J),
/// `wtc` the wake class (L, M, H, J), `category` the ADS-B emitter category
/// (A1..A7, B1..B7), `military` whether the address is in a military block.
/// With no radar the app knows only the type code and the category, and
/// the category alone settles most of it.
func aircraftKind(desc: String?, wtc: String?, category: String?, typeCode: String?, military: Bool) -> AircraftKind {
    let d: [Character]? = desc.flatMap { $0.count == 3 ? Array($0) : nil }
    let cat = category?.isEmpty == false ? category : nil
    let engine = d?[2]
    let heavy = wtc == "H" || wtc == "J"
    let large = cat == "A3" || cat == "A4" || cat == "A5"
    // 1: a fighter, unless it is large or heavy (a P-8 is drawn as an airliner)
    if cat == "A6" || (military && d?[0] == "L" && engine == "J" && !heavy && !large) { return .militaryJet }
    // 2: rotors, a gyroplane or a tiltrotor (Doc 8643: H, G, T; there is no R).
    // A tiltrotor's engine letter is often T, so it must stop here, before
    // the turboprop row.
    if let d, "HGT".contains(d[0]) { return .helicopter }
    if cat == "A7" { return .helicopter }
    // 3 to 6
    if desc == "B0-" || cat == "B2" { return .balloon }
    if desc == "D0-" || cat == "B6" { return .drone }
    if typeCode == "GLID" || cat == "B1" { return .glider }
    if desc == "L0-" || cat == "B4" { return .singlePiston }
    // 7 to 11: jets, by wake class, else by category
    if engine == "J" {
        if heavy { return .airlinerWide }
        if wtc == "L" { return .businessJet }
        if wtc != "M", cat == "A5" { return .airlinerWide }
        return cat == "A3" || cat == "A4" ? .airlinerNarrow : .businessJet
    }
    // 12 to 14: propellers, by engine and count
    if engine == "T" { return .turboprop }
    if let d, engine == "P" || engine == "E" { return d[1] == "0" || d[1] == "1" ? .singlePiston : .twinPiston }
    // 15 to 19: no description, so the category alone
    if d == nil {
        switch cat {
        case "A5": return .airlinerWide
        case "A3", "A4": return .airlinerNarrow
        case "A2": return .businessJet
        case "A1": return .singlePiston
        default: return .unknown
        }
    }
    return .unknown
}

/// The outlines, the marks on the map and the type photos, one table for the
/// radar's screen and the app: shared/aircraft-outlines.json,
/// shared/aircraft-marks.json and shared/type-photos.json, copied by scripts/aircraft-art.py into Assets.xcassets/AircraftArt.dataset.
/// Never edit the copy.
struct AircraftArt: Decodable {
    struct Outline: Decodable { let label: String; let path: String }
    /// A picture of the type, never of the aircraft itself: a Wikimedia
    /// Commons file under a licence that allows it, with its credit.
    /// `family` marks a picture of a related type (a 777-200 for a 777-300ER).
    struct TypePhoto: Decodable {
        let title: String
        let file: String
        let thumb: String
        let page: String
        let artist: String
        let licence: String
        let licenceUrl: String?
        let family: Bool?

        /// The licence's own page, only https on a host that publishes
        /// licences; nil (no link) for anything else.
        var licenceLink: URL? { AircraftArt.licenceLink(licenceUrl) }
        /// The licence as the credit says it: its short name, or for the
        /// UK Open Government Licence the statement that licence asks for.
        var licenceWords: String { AircraftArt.licenceWords(licence) }
    }

    /// Hosts a type photo's licence link may go to.
    static let licenceHosts: Set<String> = ["creativecommons.org", "commons.wikimedia.org",
                                            "www.nationalarchives.gov.uk", "nationalarchives.gov.uk"]

    /// A licence page's address, if it is https on one of `licenceHosts`
    /// with no user or port; else nil, and the licence is shown unlinked.
    static func licenceLink(_ s: String?) -> URL? {
        guard let s, let c = URLComponents(string: s), c.scheme?.lowercased() == "https",
              let host = c.host?.lowercased(), licenceHosts.contains(host),
              c.user == nil, c.password == nil, c.port == nil, let url = c.url else { return nil }
        return url
    }

    static let oglStatement = "Contains public sector information licensed under the Open Government Licence v1.0"

    static func licenceWords(_ licence: String) -> String {
        licence.hasPrefix("OGL") ? oglStatement : licence
    }
    struct TypePhotos: Decodable {
        let types: [String: TypePhoto]
        private struct Lossy: Decodable {
            let value: TypePhoto?
            init(from decoder: Decoder) throws { value = try? TypePhoto(from: decoder) }
        }
        private enum CodingKeys: String, CodingKey { case types }
        init(types: [String: TypePhoto]) { self.types = types }
        init(from decoder: Decoder) throws {
            // One entry that doesn't parse costs only itself; a table with
            // none (the script found no type-photos.json) is empty.
            let c = try decoder.container(keyedBy: CodingKeys.self)
            let all = (try? c.decodeIfPresent([String: Lossy].self, forKey: .types)) ?? nil
            types = (all ?? [:]).compactMapValues(\.value)
        }
    }

    /// The marks on the map: how big each kind is drawn, the kind of each
    /// common type code, and the companies in the airline table whose
    /// business jets are not airliners.
    struct Marks: Decodable {
        let sizes: [String: Double]
        let charter: [String]
        /// Type code to kind.
        let kinds: [String: AircraftKind]
        static let empty = Marks()
        private init() { sizes = [:]; charter = []; kinds = [:] }
        private enum CodingKeys: String, CodingKey { case sizes, charter, types }
        init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            sizes = try c.decode([String: Double].self, forKey: .sizes)
            charter = try c.decode([String].self, forKey: .charter)
            var all: [String: AircraftKind] = [:]
            for (kind, codes) in try c.decode([String: String].self, forKey: .types) {
                guard let k = AircraftKind(rawValue: kind) else { continue }
                for code in codes.split(separator: " ") { all[String(code)] = k }
            }
            kinds = all
        }
    }

    let outlines: [String: Outline]
    let typePhotos: TypePhotos
    let marks: Marks

    static let empty = AircraftArt(outlines: [:], typePhotos: TypePhotos(types: [:]))

    init(outlines: [String: Outline], typePhotos: TypePhotos, marks: Marks = .empty) {
        self.outlines = outlines; self.typePhotos = typePhotos; self.marks = marks
    }
    private enum CodingKeys: String, CodingKey { case outlines, typePhotos, marks }
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        outlines = try c.decode([String: Outline].self, forKey: .outlines)
        typePhotos = (try? c.decodeIfPresent(TypePhotos.self, forKey: .typePhotos)) ?? TypePhotos(types: [:])
        marks = (try? c.decodeIfPresent(Marks.self, forKey: .marks)) ?? .empty
    }

    /// The table from its JSON; nil when it does not parse.
    static func parse(_ data: Data) -> AircraftArt? {
        try? JSONDecoder().decode(AircraftArt.self, from: data)
    }

    /// An ICAO type code as the table keys it (C172), or nil for anything
    /// that is not one.
    static func typeCode(_ s: String?) -> String? {
        guard let t = s?.trimmingCharacters(in: .whitespaces).uppercased(),
              t.range(of: #"^[A-Z0-9]{2,4}$"#, options: .regularExpression) != nil else { return nil }
        return t
    }

    /// The type photo for a type code, if the table has one. Only a picture
    /// on Wikimedia's own servers, credited to a page on Commons.
    func typePhoto(code: String?) -> TypePhoto? {
        guard let code = Self.typeCode(code), let e = typePhotos.types[code],
              let thumb = URL(string: e.thumb), thumb.scheme == "https",
              ["upload.wikimedia.org", "thumb.wikimedia.org"].contains(thumb.host ?? ""),
              let page = URL(string: e.page), page.scheme == "https", page.host == "commons.wikimedia.org",
              !e.artist.isEmpty, !e.licence.isEmpty else { return nil }
        return e
    }

    /// The kind drawn on the map, the radar's rule (markKind in index.html).
    /// An airline's own flight is an airliner when nothing says more than "a
    /// jet, not a big one", or nothing at all: a regional jet and a business
    /// jet look the same to the rule. Not the charter companies' flights.
    func markKind(_ kind: AircraftKind, typeCode: String?, airline: String?) -> AircraftKind {
        guard let airline, !marks.charter.contains(airline), kind == .businessJet || kind == .unknown,
              typeCode.flatMap({ marks.kinds[$0] }) == nil else { return kind }
        return .airlinerNarrow
    }

    func outline(_ kind: AircraftKind) -> Outline? { outlines[kind.rawValue] ?? outlines[AircraftKind.unknown.rawValue] }

    /// One step of an outline's path, on its 64 x 64 box.
    enum Step: Equatable {
        case move(Double, Double)
        case line(Double, Double)
        case quad(Double, Double, Double, Double)
        case curve(Double, Double, Double, Double, Double, Double)
        case close
    }

    /// An outline's path read into steps: only absolute M, L, Q, C and Z,
    /// as the outlines are drawn. Nil for anything else, or a command with
    /// the wrong count of numbers.
    static func steps(_ path: String) -> [Step]? {
        var words: [String] = []
        var number = ""
        for ch in path {
            if "MLQCZ".contains(ch) {
                if !number.isEmpty { words.append(number); number = "" }
                words.append(String(ch))
            } else if ch.isNumber || ch == "." || ch == "-" {
                if ch == "-", !number.isEmpty { words.append(number); number = "" }
                number.append(ch)
            } else if ch == " " || ch == "," || ch == "\n" {
                if !number.isEmpty { words.append(number); number = "" }
            } else {
                return nil
            }
        }
        if !number.isEmpty { words.append(number) }
        var out: [Step] = []
        var i = 0
        func take(_ n: Int) -> [Double]? {
            guard i + n <= words.count else { return nil }
            let got = words[i..<(i + n)].compactMap(Double.init)
            guard got.count == n else { return nil }
            i += n
            return got
        }
        while i < words.count {
            let cmd = words[i]; i += 1
            switch cmd {
            case "M": guard let v = take(2) else { return nil }; out.append(.move(v[0], v[1]))
            case "L": guard let v = take(2) else { return nil }; out.append(.line(v[0], v[1]))
            case "Q": guard let v = take(4) else { return nil }; out.append(.quad(v[0], v[1], v[2], v[3]))
            case "C": guard let v = take(6) else { return nil }; out.append(.curve(v[0], v[1], v[2], v[3], v[4], v[5]))
            case "Z": out.append(.close)
            default: return nil
            }
        }
        return out.isEmpty ? nil : out
    }
}
