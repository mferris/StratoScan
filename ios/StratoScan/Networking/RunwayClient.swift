import UIKit

/// The runways round the radar, each a line between its two ends, from the
/// app's own table (OurAirports, public domain; scripts/runways.py writes it
/// and the radar's together). Nothing is asked of any server for them: until
/// 2026-12-29 they came from the radar, or OpenStreetMap's Overpass service.
enum RunwayClient {
    /// Past the ring by the radar's own margin, so a runway at its edge shows.
    static let padNm = 2.5

    /// GeoJSON (a FeatureCollection of LineStrings, each with "aeroway"
    /// "runway") for MLNShape(data:encoding:), or nil when there are none.
    static func geoJSON(center: Coordinate, rangeNm: Double) async -> Data? {
        guard let table = NSDataAsset(name: "Runways")?.data else { return nil }
        return round(center, rangeNm: rangeNm + padNm, in: table)
    }

    /// The table's runways with an end in the box `rangeNm` each way round
    /// `c`. A line that doesn't read is passed over.
    static func round(_ c: Coordinate, rangeNm: Double, in table: Data) -> Data? {
        let dLat = rangeNm / 60, dLon = dLat / max(cos(c.lat * .pi / 180), 0.01)
        func turn(_ lon: Double) -> Double { lon - 360 * ((lon - c.lon) / 360).rounded() }
        func inside(_ lat: Double, _ lon: Double) -> Bool { abs(lat - c.lat) <= dLat && abs(lon - c.lon) <= dLon }
        var features: [[String: Any]] = []
        for line in String(decoding: table, as: UTF8.self).split(separator: "\n") where !line.hasPrefix("#") {
            let f = line.split(separator: "\t", omittingEmptySubsequences: false)
            guard f.count == 6, let lat1 = Double(f[2]), let lon1 = Double(f[3]).map(turn),
                  let lat2 = Double(f[4]), let lon2 = Double(f[5]).map(turn),
                  inside(lat1, lon1) || inside(lat2, lon2) else { continue }
            features.append(["type": "Feature", "properties": ["aeroway": "runway"],
                             "geometry": ["type": "LineString", "coordinates": [[lon1, lat1], [lon2, lat2]]]])
        }
        guard !features.isEmpty else { return nil }
        return try? JSONSerialization.data(withJSONObject: ["type": "FeatureCollection", "features": features])
    }
}
