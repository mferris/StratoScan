import Foundation

/// The flight numbers on record between two airports, for "A flight by its
/// route" (2026-12-31). The same table and the same order as at the radar's
/// screen (deploy/events.py, `flights_between` and `find_route`), so a search
/// finds the same on every phone and every radar. The table is in the app,
/// made by scripts/flight-routes.py from Virtual Radar Server's standing data
/// (CC0): a search asks nobody.
enum FlightRoutes {
    /// As many as are listed, as at the radar.
    static let most = 60

    struct Found: Equatable {
        var callsigns: [String]
        /// How many more are on record than are listed.
        var more: Int
    }

    /// A gzip file's contents; nothing when it can't be read. Only the plain
    /// header that scripts/flight-routes.py writes: no name, no extra fields.
    static func unpacked(_ gz: Data) -> Data? {
        let b = Data(gz)
        guard b.count > 18, b[0] == 0x1f, b[1] == 0x8b, b[2] == 8, b[3] == 0 else { return nil }
        return try? (b.subdata(in: 10..<(b.count - 8)) as NSData).decompressed(using: .zlib) as Data
    }

    /// Every callsign on record from one airport to another without a stop,
    /// by their four-letter codes, as the table has them.
    static func between(_ from: String, _ to: String, in table: Data) -> [String] {
        let key = Data((from + to + "\t").utf8)
        var at = table.startIndex
        // a line begins with the pair: at the top, or after a line's end
        while let hit = table.range(of: key, in: at..<table.endIndex) {
            if hit.lowerBound == table.startIndex || table[hit.lowerBound - 1] == 0x0a {
                let end = table[hit.upperBound...].firstIndex(of: 0x0a) ?? table.endIndex
                return String(decoding: table[hit.upperBound..<end], as: UTF8.self).split(separator: ";").flatMap { group -> [String] in
                    let parts = group.split(separator: ":")
                    guard parts.count == 2 else { return [] }
                    return parts[1].split(separator: ",").map { String(parts[0]) + $0 }
                }
            }
            at = hit.upperBound
        }
        return []
    }

    /// The airlines the app knows first, then the rest; each airline's by number.
    static func listed(_ callsigns: [String], known: Set<String>) -> Found {
        func digits(_ c: String) -> Int { c.dropFirst(3).prefix(while: \.isNumber).count }
        let all = callsigns.filter { WatchFlightNumber.parse($0, iataToIcao: [:]) == .callsign($0) }.sorted { a, b in
            let (ka, kb) = (known.contains(String(a.prefix(3))), known.contains(String(b.prefix(3))))
            if ka != kb { return ka }
            if a.prefix(3) != b.prefix(3) { return a.prefix(3) < b.prefix(3) }
            let (da, db) = (digits(a), digits(b))
            return da == db ? a < b : da < db
        }
        return Found(callsigns: Array(all.prefix(most)), more: max(0, all.count - most))
    }
}
