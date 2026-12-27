import Foundation

/// The turbulence forecast as the relay gives it (#256, relay/src/turbulence.js):
/// every area and pilot's report the US publishes just now, the same for
/// everyone. Which of it lies on a flight's way is worked out here, on the
/// phone, so nobody is told which flight it is for.
struct TurbulenceForecast: Decodable, Equatable {
    struct Area: Decodable, Equatable {
        var kind: String            // "turbulence" or "storms"
        var sev: String             // "moderate" or "severe"
        var base: Double            // feet
        var top: Double
        var from: Int
        var to: Int
        var pts: [[Double]]         // [lat, lon]
    }
    struct Report: Decodable, Equatable {
        var at: Int
        var lat: Double
        var lon: Double
        var alt: Double
        var sev: String
    }
    /// When its oldest part was read.
    var at: Int
    /// How far ahead the areas of turbulence reach.
    var until: Int
    /// The parts that could not be read.
    var missing: [String]
    var areas: [Area]
    var reports: [Report]
    /// Pilots' reports of light turbulence; nothing from an older relay.
    var light: [Report]?

    /// The answer read, with anything not a place on the earth left out;
    /// nil when it is not a forecast.
    static func read(_ data: Data) -> TurbulenceForecast? {
        guard var f = try? JSONDecoder().decode(TurbulenceForecast.self, from: data) else { return nil }
        func place(_ lat: Double, _ lon: Double) -> Bool { abs(lat) <= 90 && abs(lon) <= 180 }
        let whole = f.areas.count
        f.areas = f.areas.filter { a in a.pts.count >= 3 && a.pts.allSatisfy { $0.count == 2 && place($0[0], $0[1]) } }
        if f.areas.count != whole { f.missing.append("some") }
        f.reports = f.reports.filter { place($0.lat, $0.lon) }
        f.light = f.light?.filter { place($0.lat, $0.lon) }
        return f
    }
}

/// What of it lies on one flight's way. Pure: places, times and heights in,
/// stretches out (tests/test_app_turbulence.py compiles this as it stands).
///
/// The way is the short one to the destination, as the map's dashed line is,
/// and the height is a guess: the height it is at, or a usual cruise height
/// while it climbs, down again at 3 nm for each 1,000 ft at the end. An
/// airliner held level low, far from its destination, may stay there or go
/// on up: every height between counts, so that what is waiting above it is
/// not taken for clear air.
struct TurbulenceAhead: Equatable {
    /// Light is only ever reported: the US forecast starts at moderate.
    enum Level: Int { case light, moderate, severe }
    struct Stretch: Equatable {
        var kind: String
        var level: Level
        /// Pilots' reports only: no forecast covers it.
        var reported: Bool
        var from: Int
        var to: Int
        /// Its part of the way, [lat, lon].
        var points: [[Double]]
    }
    enum Coverage: Equatable { case whole, part, none, unread }

    var stretches: [Stretch]
    /// How much of the rest of the way the US turbulence forecast covers.
    var coverage: Coverage
    var readAt: Int

    static let stepNm = 10.0
    static let cruiseFt = 34_000.0, climbFpm = 1_800.0, climbingFpm = 500.0, climbMinGsKt = 200.0
    /// Level at this height or above, it is taken to have its cruise height.
    static let settledFt = 18_000.0
    static let descentFtPerNm = 1_000.0 / 3
    static let marginFt = 1_000.0
    static let reportNm = 40.0, reportFt = 3_000.0, reportLastsS = 5_400

    /// The 48 states and the water beside them, about as far as the US
    /// turbulence forecast (G-AIRMET) is drawn.
    static let covered: [[Double]] = [
        [49, -125], [49, -95], [48.3, -88], [47, -84], [45.5, -82.3], [42, -82.5], [43.6, -79], [45, -74.8], [45.2, -71.5],
        [47.6, -69.5], [47.5, -67.6], [44.5, -66.5], [41, -69], [35, -74], [30, -78.5], [25, -78.5], [24.3, -82], [28.5, -85],
        [28.5, -96], [25.7, -96.8], [25.7, -98], [27.3, -100], [29.3, -101.5], [28.8, -103.2], [29.5, -104.8],
        [31.3, -106.5], [31.2, -111], [32.4, -117.5], [34.3, -121], [40, -125]]

    /// Whether a place is inside an area, either side of the 180th meridian:
    /// its corners are taken one after another, each the short way from the
    /// last, so an area across that meridian stays in one piece.
    static func inside(_ p: [Double], _ ring: [[Double]]) -> Bool {
        guard ring.count >= 3 else { return false }
        func short(_ lon: Double) -> Double {
            let d = lon.truncatingRemainder(dividingBy: 360)
            return d > 180 ? d - 360 : (d < -180 ? d + 360 : d)
        }
        var odd = false
        var xa = short(ring[0][1] - p[1]), ya = ring[0][0] - p[0]
        for k in 1...ring.count {
            let next = ring[k % ring.count], last = ring[k - 1]
            let xb = xa + short(next[1] - last[1]), yb = next[0] - p[0]
            if (ya > 0) != (yb > 0), 0 < xa + (xb - xa) * ya / (ya - yb) { odd.toggle() }
            xa = xb
            ya = yb
        }
        return odd
    }

    /// The heights it may have `t` seconds from now, `left` nm from its
    /// destination: one, or all from the one it is held at to the one it
    /// would have climbed to. `age` is how long ago `alt` was heard, `far`
    /// how far it was from its destination then.
    static func heights(alt: Double, vrate: Double?, gs: Double, airliner: Bool, age: Double, far: Double,
                        after t: Double, left: Double) -> ClosedRange<Double> {
        let down = max(0, left * descentFtPerNm)
        let climbs = airliner || gs >= climbMinGsKt
        let rate = vrate ?? 0
        guard climbs, alt < cruiseFt, rate > -climbingFpm else { return min(alt, down)...min(alt, down) }
        let up = min(cruiseFt, alt + climbFpm * (t + age) / 60, down)
        if rate >= climbingFpm { return up...up }
        // level, or no rate heard: on its way up unless it is high enough to
        // be cruising, or low because it is arriving
        let held = min(alt, down)
        return alt < settledFt && far * descentFtPerNm > alt + 10_000 ? min(held, up)...max(held, up) : held...held
    }

    /// `etaS` is the time to the destination. Nothing when it is there.
    static func look(_ f: TurbulenceForecast, from here: [Double], to dest: [Double], alt: Double, vrate: Double?, gs: Double,
                     airliner: Bool, heardAt: Int, etaS: Int, now: Int) -> TurbulenceAhead? {
        guard here.count == 2, dest.count == 2, etaS > 0 else { return nil }
        let whole = WatchMatch.distanceNm(here, dest)
        guard whole > stepNm else { return nil }
        // only what can be on the way at all
        let areas = f.areas.filter { $0.to > now && $0.from < now + etaS }
        let reports = (f.reports + (f.light ?? [])).filter { now - $0.at <= reportLastsS }
        let canRead = f.missing.allSatisfy { $0 == "reports" }

        var out: [Stretch] = []
        var steps = 0, known = 0
        var d = 0.0
        while d < whole {
            let p = d == 0 ? here : WatchMatch.toward(here, dest, nm: d)
            let t = Double(etaS) * d / whole
            let at = now + Int(t)
            let h = heights(alt: alt, vrate: vrate, gs: gs, airliner: airliner, age: Double(max(0, now - heardAt)), far: whole, after: t, left: whole - d)
            steps += 1
            if canRead, at <= f.until, inside(p, covered) { known += 1 }

            let hit = areas.filter { $0.from <= at && at < $0.to && $0.base - marginFt <= h.upperBound && h.lowerBound <= $0.top + marginFt && inside(p, $0.pts) }
            let worst = hit.first { $0.kind == "turbulence" && $0.sev == "severe" } ?? hit.first { $0.kind == "storms" } ?? hit.first
            var found = worst.map { (kind: $0.kind, level: $0.sev == "severe" ? Level.severe : .moderate, reported: false) }
            if found?.level != .severe {
                let told = reports.filter { at - $0.at <= reportLastsS && $0.alt >= h.lowerBound - reportFt && $0.alt <= h.upperBound + reportFt && WatchMatch.distanceNm([$0.lat, $0.lon], p) <= reportNm }
                if told.contains(where: { $0.sev == "severe" }) {
                    found = ("turbulence", .severe, true)
                } else if found == nil, !told.isEmpty {
                    found = ("turbulence", told.contains { $0.sev == "moderate" } ? .moderate : .light, true)
                }
            }
            let next = min(d + stepNm, whole)
            if let found {
                let end = now + Int(Double(etaS) * next / whole)
                let endPoint = next >= whole ? dest : WatchMatch.toward(here, dest, nm: next)
                if let last = out.last, last.to >= at - 1, last.kind == found.kind, last.level == found.level, last.reported == found.reported {
                    out[out.count - 1].to = end
                    out[out.count - 1].points.append(endPoint)
                } else {
                    out.append(Stretch(kind: found.kind, level: found.level, reported: found.reported, from: at, to: end, points: [p, endPoint]))
                }
            }
            d = next
        }
        let coverage: Coverage = !canRead ? .unread : known == steps ? .whole : known == 0 ? .none : .part
        return TurbulenceAhead(stretches: out, coverage: coverage, readAt: f.at)
    }
}

/// What is said of it. Always a forecast or a report, never "smooth".
enum TurbulenceWords {
    static func minutes(_ s: Int, spoken: Bool) -> String {
        let m = max(5, Int((Double(s) / 300).rounded()) * 5)      // no finer than it is known
        let h = m / 60, r = m % 60
        if spoken {
            let hours = h == 1 ? "1 hour" : "\(h) hours"
            return h == 0 ? "\(r) minutes" : (r == 0 ? hours : "\(hours) \(r) minutes")
        }
        return h == 0 ? "\(r) min" : (r == 0 ? "\(h) h" : "\(h) h \(r) min")
    }

    static func line(_ s: TurbulenceAhead.Stretch, now: Int, spoken: Bool = false) -> String {
        let what = s.kind == "storms" ? "Thunderstorms" : ["Light", "Moderate", "Severe"][s.level.rawValue] + " turbulence"
        let known = s.reported ? "reported" : "forecast"
        return s.from - now < 150 ? "\(what) \(known) here, for about \(minutes(s.to - now, spoken: spoken))."
            : "\(what) \(known) in about \(minutes(s.from - now, spoken: spoken))."
    }

    /// The page's lines: what is ahead, then what is not known.
    static func lines(_ a: TurbulenceAhead, now: Int) -> [String] {
        let all = a.stretches.filter { $0.to > now }
        let ahead = all.filter { $0.level != .light }
        var out = ahead.prefix(5).map { line($0, now: now) }
        if ahead.count > 5 {
            // the worst is never only counted
            if let worst = ahead.dropFirst(5).first(where: { $0.level == .severe }) { out.append(line(worst, now: now)) }
            out.append("More on the way: see the map.")
        }
        if ahead.count != all.count { out.append("Light turbulence reported in places.") }
        switch a.coverage {
        case .whole: if ahead.isEmpty { out.append("No moderate or severe turbulence forecast on the way, at its likely height.") }
        case .part: out.append(ahead.isEmpty ? "None forecast over the mainland US. The rest of the way has no forecast here." : "Part of the way has no forecast here.")
        case .none: out.append("The turbulence forecast covers only the mainland US.")
        case .unread: out.append("Some of the forecast could not be read.")
        }
        var seen = Set<String>()
        return out.filter { seen.insert($0).inserted }
    }

    static func source(_ a: TurbulenceAhead) -> String {
        let clock = Date(timeIntervalSince1970: TimeInterval(a.readAt)).formatted(date: .omitted, time: .shortened)
        return "NOAA forecasts and pilots' reports, \(clock). An estimate, not for flying."
    }
}
