import Foundation

/// Santa's flight, worked out from the clock alone (no service, no request):
/// west with the night, each place just after its own midnight. The phone
/// and its radar are stops of their own, put in on this phone and told to
/// nobody: every radar and app sees him come to it.
struct Santa {
    struct Stop: Equatable {
        let name: String
        let at: Coordinate
        /// Seconds ahead of GMT at Christmas.
        let zone: Int
        /// One of this person's own places, where he stays a little longer.
        var own = false
    }
    struct Fix: Equatable {
        enum Phase: Equatable { case waiting, flying, delivering, home }
        let phase: Phase
        let at: Coordinate
        /// Where he is delivering.
        let place: String?
        let next: String?
        let knots: Double
        /// He is heading east on the map: the sleigh is drawn the other way round.
        let eastward: Bool
        let trail: [Coordinate]
    }
    private struct Visit { let stop: Stop; let arrive: Date; let leave: Date }

    static let pole = Coordinate(lat: 80, lon: -150)
    static let feet = 60_000
    /// Midnight GMT as December 25 begins, in the year `now` is in.
    static func christmas(_ now: Date) -> Date {
        var c = Calendar(identifier: .gregorian)
        c.timeZone = TimeZone(secondsFromGMT: 0)!
        return c.date(from: DateComponents(year: c.component(.year, from: now), month: 12, day: 25))!
    }
    /// From when it is Christmas Eve somewhere until he has been home a while.
    static func inSeason(_ now: Date) -> Bool {
        let t = now.timeIntervalSince(christmas(now)) / 3600
        return t >= -38 && t < 24
    }

    /// Where the switch is kept: one for each year, so turning him off lasts
    /// one Christmas. 2026's is the name build 27 gave it.
    static func switchKey(_ now: Date) -> String {
        var c = Calendar(identifier: .gregorian)
        c.timeZone = TimeZone(secondsFromGMT: 0)!
        let year = c.component(.year, from: now)
        return year <= 2026 ? "stratoscan.santa" : "stratoscan.santa.\(year)"
    }

    private let visits: [Visit]
    private let start: Date
    private let end: Date

    /// `own`: the phone's and the radar's places, as far as they are known.
    init(now: Date, own: [Stop] = []) {
        let day = Self.christmas(now)
        var stops = Self.cities
        for s in own { Self.put(s, into: &stops) }
        // Each zone's stops share the time from its midnight to the next
        // zone's; the last has an hour. What is not spent at the stops goes
        // to the flying between, by distance.
        let zones = stops.reduce(into: [Int]()) { if $0.last != $1.zone { $0.append($1.zone) } }
        var all: [Visit] = []
        for (i, z) in zones.enumerated() {
            let group = stops.filter { $0.zone == z }
            let from = day.addingTimeInterval(-Double(z))
            let nextStop = i + 1 < zones.count ? stops.first { $0.zone == zones[i + 1] }!.at : Self.pole
            let length = i + 1 < zones.count ? Double(z - zones[i + 1]) : 3600
            let shares = group.map { $0.own ? 3.0 : 1.0 }
            let stay = min(100, length / 3 / shares.reduce(0, +))
            let flying = length - stay * shares.reduce(0, +)
            let legs = group.indices.map { Self.nm(group[$0].at, $0 + 1 < group.count ? group[$0 + 1].at : nextStop) }
            let total = max(1, legs.reduce(0, +))
            var t = from
            for (j, s) in group.enumerated() {
                let leave = t.addingTimeInterval(stay * shares[j])
                all.append(Visit(stop: s, arrive: t, leave: leave))
                t = leave.addingTimeInterval(flying * legs[j] / total)
            }
        }
        visits = all
        start = all[0].arrive.addingTimeInterval(-3600)
        end = day.addingTimeInterval(-Double(zones.last!) + 3600)
    }

    /// Into its own zone's stops, where it is least out of the way.
    private static func put(_ s: Stop, into stops: inout [Stop]) {
        guard let first = stops.firstIndex(where: { $0.zone <= s.zone }) else { stops.append(s); return }
        let last = stops.lastIndex { $0.zone == s.zone } ?? first - 1
        var best = first, least = Double.infinity
        if first <= last {
            for i in first...(last + 1) {
                let a = i > 0 ? stops[i - 1].at : pole, b = i < stops.count ? stops[i].at : pole
                let extra = nm(a, s.at) + nm(s.at, b) - nm(a, b)
                if extra < least { least = extra; best = i }
            }
        }
        stops.insert(s, at: best)
    }

    /// When he comes to this person's own place.
    var ownArrival: Date? { visits.first { $0.stop.own }?.arrive }

    func fix(_ now: Date) -> Fix {
        let here = place(now)
        let before = place(now.addingTimeInterval(-60)), after = place(now.addingTimeInterval(60))
        let from = here.phase == .flying ? before.at : here.at
        let trail = here.phase == .waiting || here.phase == .home ? [] :
            (0...36).map { place(now.addingTimeInterval(-Double($0) * 10)).at }
        return Fix(phase: here.phase, at: here.at, place: here.place, next: here.next, knots: here.knots,
                   eastward: Geo.localOffset(of: after.at, from: from).east > 0, trail: trail)
    }

    private func place(_ now: Date) -> (phase: Fix.Phase, at: Coordinate, place: String?, next: String?, knots: Double) {
        if now < start { return (.waiting, Self.pole, nil, visits[0].stop.name, 0) }
        if now >= end { return (.home, Self.pole, nil, nil, 0) }
        guard let i = visits.lastIndex(where: { $0.arrive <= now }) else {
            return leg(Self.pole, visits[0].stop.at, start, visits[0].arrive, now, visits[0].stop.name)
        }
        let v = visits[i], next = i + 1 < visits.count ? visits[i + 1] : nil
        if now < v.leave { return (.delivering, v.stop.at, v.stop.name, next?.stop.name ?? "HOME", 0) }
        return leg(v.stop.at, next?.stop.at ?? Self.pole, v.leave, next?.arrive ?? end, now, next?.stop.name ?? "HOME")
    }

    private func leg(_ a: Coordinate, _ b: Coordinate, _ from: Date, _ to: Date, _ now: Date, _ next: String)
        -> (phase: Fix.Phase, at: Coordinate, place: String?, next: String?, knots: Double) {
        let br = Geo.haversineBearingRange(lat1: a.lat, lon1: a.lon, lat2: b.lat, lon2: b.lon)
        let length = max(1, to.timeIntervalSince(from))
        let done = min(1, max(0, now.timeIntervalSince(from) / length))
        return (.flying, Geo.destination(from: a, bearing: br.bearing, rangeNm: br.range * done), nil, next, br.range / length * 3600)
    }

    static func nm(_ a: Coordinate, _ b: Coordinate) -> Double {
        Geo.haversineBearingRange(lat1: a.lat, lon1: a.lon, lat2: b.lat, lon2: b.lon).range
    }

    /// The person's own stops. A phone beside its radar is one place. The
    /// radar's zone is the phone's when they are near each other, else that
    /// of the nearest city here.
    static func own(phone: Coordinate?, radar: Coordinate?, zone: Int) -> [Stop] {
        var out: [Stop] = []
        if let phone { out.append(Stop(name: "YOU", at: phone, zone: zone, own: true)) }
        if let radar {
            let apart = phone.map { nm($0, radar) }
            if (apart ?? .infinity) > 2 {
                let near = cities.min { nm($0.at, radar) < nm($1.at, radar) }!
                out.append(Stop(name: "YOUR RADAR", at: radar, zone: (apart ?? .infinity) < 100 ? zone : near.zone, own: true))
            }
        }
        return out
    }

    /// In the order he goes: by zone from the date line west, and within a
    /// zone along one path rather than to and fro.
    static let cities: [Stop] = places.map { Stop(name: $0.1, at: Coordinate(lat: $0.2, lon: $0.3), zone: Int($0.0 * 3600)) }

    private typealias Place = (Double, String, Double, Double)
    private static let places: [Place] = [
        (14, "KIRITIMATI", 1.87, -157.43),
        (13, "APIA", -13.83, -171.77), (13, "NUKU'ALOFA", -21.14, -175.2), (13, "AUCKLAND", -36.85, 174.76), (13, "CHRISTCHURCH", -43.53, 172.64),
        (12, "SUVA", -18.14, 178.44), (12, "MAJURO", 7.09, 171.38),
        (11, "NOUMEA", -22.27, 166.46), (11, "SYDNEY", -33.87, 151.21), (11, "MELBOURNE", -37.81, 144.96),
        (10.5, "ADELAIDE", -34.93, 138.6),
        (10, "BRISBANE", -27.47, 153.03), (10, "PORT MORESBY", -9.44, 147.18), (10, "GUAM", 13.44, 144.79),
        (9.5, "DARWIN", -12.46, 130.84),
        (9, "TOKYO", 35.68, 139.69), (9, "SEOUL", 37.57, 126.98),
        (8, "BEIJING", 39.9, 116.4), (8, "SHANGHAI", 31.23, 121.47), (8, "HONG KONG", 22.32, 114.17), (8, "MANILA", 14.6, 120.98), (8, "PERTH", -31.95, 115.86), (8, "SINGAPORE", 1.35, 103.82),
        (7, "JAKARTA", -6.21, 106.85), (7, "BANGKOK", 13.76, 100.5),
        (6, "DHAKA", 23.81, 90.41),
        (5.75, "KATHMANDU", 27.72, 85.32),
        (5.5, "DELHI", 28.61, 77.21), (5.5, "MUMBAI", 19.08, 72.88), (5.5, "COLOMBO", 6.93, 79.86),
        (5, "KARACHI", 24.86, 67.0), (5, "TASHKENT", 41.3, 69.24),
        (4, "DUBAI", 25.2, 55.27),
        (3, "MOSCOW", 55.76, 37.62), (3, "ISTANBUL", 41.01, 28.98), (3, "NAIROBI", -1.29, 36.82), (3, "ANTANANARIVO", -18.88, 47.51),
        (2, "CAPE TOWN", -33.92, 18.42), (2, "CAIRO", 30.04, 31.24), (2, "ATHENS", 37.98, 23.73), (2, "HELSINKI", 60.17, 24.94),
        (1, "STOCKHOLM", 59.33, 18.07), (1, "BERLIN", 52.52, 13.4), (1, "ROME", 41.9, 12.5), (1, "PARIS", 48.86, 2.35), (1, "MADRID", 40.42, -3.7), (1, "LAGOS", 6.52, 3.38),
        (0, "ACCRA", 5.6, -0.19), (0, "LISBON", 38.72, -9.14), (0, "LONDON", 51.51, -0.13), (0, "DUBLIN", 53.35, -6.26), (0, "REYKJAVIK", 64.15, -21.94),
        (-1, "PRAIA", 14.93, -23.51),
        (-3, "RIO DE JANEIRO", -22.91, -43.17), (-3, "BUENOS AIRES", -34.6, -58.38), (-3, "SANTIAGO", -33.45, -70.67),
        (-3.5, "ST. JOHN'S", 47.56, -52.71),
        (-4, "HALIFAX", 44.65, -63.58), (-4, "SAN JUAN", 18.47, -66.11), (-4, "CARACAS", 10.48, -66.9),
        (-5, "LIMA", -12.05, -77.04), (-5, "BOGOTA", 4.71, -74.07), (-5, "MIAMI", 25.76, -80.19), (-5, "ATLANTA", 33.75, -84.39), (-5, "NEW YORK", 40.71, -74.01), (-5, "TORONTO", 43.65, -79.38),
        (-6, "CHICAGO", 41.88, -87.63), (-6, "DALLAS", 32.78, -96.8), (-6, "MEXICO CITY", 19.43, -99.13),
        (-7, "PHOENIX", 33.45, -112.07), (-7, "DENVER", 39.74, -104.99), (-7, "CALGARY", 51.05, -114.07),
        (-8, "VANCOUVER", 49.28, -123.12), (-8, "SAN FRANCISCO", 37.77, -122.42), (-8, "LOS ANGELES", 34.05, -118.24),
        (-9, "ANCHORAGE", 61.22, -149.9),
        (-10, "HONOLULU", 21.31, -157.86),
        (-11, "PAGO PAGO", -14.28, -170.7),
    ]
}
