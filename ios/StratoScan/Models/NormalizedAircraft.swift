import Foundation

/// Pure, stateless computation from a raw aircraft.json entry — mirrors
/// normalizeAircraft() in the web version exactly, including the decision
/// of when to trust readsb's precomputed r_dst/r_dir vs. deriving bearing/
/// range via haversine ourselves.
struct NormalizedAircraft {
    let hex: String
    let cs: String
    let bearing: Double
    let range: Double
    let alt: Altitude
    let hdg: Double
    /// The heading actually reported, nil when there is none: `hdg` falls
    /// back to the bearing so the blip points somewhere, but the details
    /// view says "—" then, as the kiosk does (#77).
    let realHdg: Double?
    let speed: Double?
    let lat: Double?
    let lon: Double?
    let airlineIcao: String?
    let airline: Airline?
    /// The military operator named by the hex block ("US military"), if any.
    let military: String?
    /// From the core feed (nil from plain aircraft.json): see RawAircraft.
    let raw: RawAircraft

    /// - Parameter trustPrecomputed: false when a HOME_OVERRIDE is active —
    ///   r_dst/r_dir are relative to the receiver's real antenna position,
    ///   not an override display center, and must not be used in that case.
    static func normalize(_ a: RawAircraft, home: Coordinate?, trustPrecomputed: Bool) -> NormalizedAircraft? {
        var bearing: Double
        var range: Double

        if trustPrecomputed, let rDst = a.rDst, let rDir = a.rDir {
            range = rDst
            bearing = rDir
        } else if let home, let lat = a.lat, let lon = a.lon {
            let hb = Geo.haversineBearingRange(lat1: home.lat, lon1: home.lon, lat2: lat, lon2: lon)
            bearing = hb.bearing
            range = hb.range
        } else {
            return nil
        }

        let alt = a.altBaro ?? a.altGeom ?? .unknown
        let realHdg = a.track ?? a.trueHeading ?? a.magHeading ?? a.calcTrack
        let hdg = realHdg ?? bearing
        let cs = (a.flight?.trimmingCharacters(in: .whitespaces)).flatMap { $0.isEmpty ? nil : $0 } ?? a.hex.uppercased()

        // scheduled/charter flights are 3 letters + a number (e.g. DAL1234);
        // GA tail numbers (N1182D) and hex-fallback callsigns won't match,
        // and correctly get labeled "Private Aircraft" with no route lookup
        //
        // Military outranks the callsign, as in the web version: an Army
        // Apache calling itself ZEUS41 has a callsign that is not an
        // airline's, and was labeled "Private Aircraft". The hex block
        // says who is flying, whatever the crew typed.
        let military = AirlineTable.militaryOperator(hex: a.hex)
        var airlineIcao: String? = nil
        // an address shown for want of a callsign (ABC123) is not one
        if military == nil, cs != a.hex.uppercased(), let range3 = cs.range(of: #"^[A-Z]{3}\d"#, options: .regularExpression) {
            airlineIcao = String(cs[cs.startIndex..<range3.upperBound].dropLast())
        }
        let airline = airlineIcao.flatMap { AirlineTable.byICAO[$0] }

        return NormalizedAircraft(
            hex: a.hex, cs: cs, bearing: bearing, range: range, alt: alt, hdg: hdg, realHdg: realHdg,
            speed: a.gs, lat: a.lat, lon: a.lon, airlineIcao: airlineIcao, airline: airline,
            military: military, raw: a
        )
    }
}

