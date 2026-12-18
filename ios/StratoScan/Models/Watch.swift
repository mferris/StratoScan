import Foundation

/// One thing the owner asked to be told about: a flight on a date, one
/// aircraft, a type, or a group of notable aircraft (#153). Kept on this
/// phone only (WatchFile); nothing here is sent anywhere.
///
/// Not the Apple Watch: that is ios/StratoScan/Watch and StratoScanWatch.
/// All times are Unix seconds.
struct Watch: Codable, Identifiable, Equatable {
    var id: UUID
    var created: Int
    var target: Target
    /// Flights only: why the owner cares about this flight.
    var role: Role?
    var place: Place
    /// Kept sorted, in the order of `Moment.allCases`, with no repeats
    /// (WatchRules.normalized).
    var moments: [Moment]
    var showOnRadar: Bool
    /// 32 random bytes, base64 in the file. Kept with the watch so that
    /// removing a watch removes its secret. Never logged.
    var secret: Data
    /// The owner's own words. Never leaves the phone.
    var note: String?
    /// Filled in later by the rules, once an aircraft matches.
    var matched: Matched?

    struct Target: Codable, Equatable {
        enum Kind: String, Codable, CaseIterable { case flight, aircraft, type, group }
        var kind: Kind
        /// Flight: as typed, upper case, no spaces.
        var number: String?
        /// Flight: "YYYY-MM-DD", with no time zone.
        var date: String?
        /// Flight or aircraft.
        var callsign: String?
        /// Aircraft: 6 lower-case hex digits.
        var hex: String?
        /// Aircraft.
        var reg: String?
        /// Type: the ICAO designator.
        var typeCode: String?
        /// Group: an id from the shared table (NotableGroups).
        var group: String?

        init(kind: Kind, number: String? = nil, date: String? = nil, callsign: String? = nil,
             hex: String? = nil, reg: String? = nil, typeCode: String? = nil, group: String? = nil) {
            self.kind = kind; self.number = number; self.date = date; self.callsign = callsign
            self.hex = hex; self.reg = reg; self.typeCode = typeCode; self.group = group
        }
    }

    enum Role: String, Codable, CaseIterable { case onIt = "on_it", meeting, following }

    struct Place: Codable, Equatable {
        enum Kind: String, Codable, CaseIterable { case radar, me, saved, open }
        var kind: Kind
        /// Radar: which one.
        var unit: String?
        /// Saved: its name and where it is.
        var name: String?
        var lat: Double?
        var lon: Double?

        init(kind: Kind, unit: String? = nil, name: String? = nil, lat: Double? = nil, lon: Double? = nil) {
            self.kind = kind; self.unit = unit; self.name = name; self.lat = lat; self.lon = lon
        }
    }

    enum Moment: String, Codable, CaseIterable { case tookOff = "took_off", heard, near, approach, landed }

    struct Matched: Codable, Equatable {
        var hex: String?
        var reg: String?
        var callsign: String?
        var origin: String?
        var destination: String?
        var state: State?
        var firstMatchedAt: Int?
        var lastSeenAt: Int?
        var landedAt: Int?

        init(hex: String? = nil, reg: String? = nil, callsign: String? = nil, origin: String? = nil,
             destination: String? = nil, state: State? = nil, firstMatchedAt: Int? = nil,
             lastSeenAt: Int? = nil, landedAt: Int? = nil) {
            self.hex = hex; self.reg = reg; self.callsign = callsign; self.origin = origin
            self.destination = destination; self.state = state; self.firstMatchedAt = firstMatchedAt
            self.lastSeenAt = lastSeenAt; self.landedAt = landedAt
        }
    }

    enum State: String, Codable, CaseIterable {
        case waiting, airborne, estimated, approach, landed
        case probablyLanded = "probably_landed", lost
    }
}
