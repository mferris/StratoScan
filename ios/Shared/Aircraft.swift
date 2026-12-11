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

struct AircraftFeedResponse: Decodable {
    let aircraft: [RawAircraft]
    let now: Double?
    /// When the receiver last wrote its list, by the radar's clock, as `now`
    /// is (core feeds since 2026-11-15; nil from an older radar, or when the
    /// list couldn't be read).
    var heardAt: Double? = nil
    /// Only from the core feed (/api/aircraft): the 20 nm ring's counts,
    /// worked out on the radar exactly as the kiosk counts.
    var counts: FeedCounts? = nil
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
/// One stop: its IATA code (else ICAO), its city and the airport's name.
struct FeedRouteStop: Decodable { let code: String?; let city: String?; let name: String? }
struct FeedType: Decodable { let code: String?; let name: String?; let desc: String? }
struct FeedOwner: Decodable { let name: String; let country: String? }
/// Why an aircraft is notable, worked out on the radar (labels.rare_reason):
/// kind "notable" (plane-alert-db), "military", "type" or "first". Never a
/// person's name: the feed is public (#77).
struct FeedRare: Decodable {
    let kind: String
    let label: String
    let operatorName: String?
    enum CodingKeys: String, CodingKey { case kind, label; case operatorName = "operator" }
}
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

    var isNetwork: Bool { source == "network" }

    enum CodingKeys: String, CodingKey {
        case hex, flight, lat, lon, gs, track, source, reg, owner, alt
        case squawk, vrate, band, rare, sightings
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
        owner = try? c.decodeIfPresent(FeedOwner.self, forKey: .owner)
        squawk = try? c.decodeIfPresent(String.self, forKey: .squawk)
        // The core feed says "vrate"; plain aircraft.json, baro_rate or geom_rate.
        vrate = (try? c.decodeIfPresent(Double.self, forKey: .vrate)) ?? (try? c.decodeIfPresent(Double.self, forKey: .baroRate))
            ?? (try? c.decodeIfPresent(Double.self, forKey: .geomRate)) ?? nil
        band = try? c.decodeIfPresent(String.self, forKey: .band)
        rare = try? c.decodeIfPresent(FeedRare.self, forKey: .rare)
        sightings = try? c.decodeIfPresent(FeedSightings.self, forKey: .sightings)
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
