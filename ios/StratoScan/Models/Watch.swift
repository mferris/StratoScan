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
        /// Flight: whether `date` is the day it leaves or the day it
        /// arrives. Nothing means the day it leaves.
        var dateIs: DateIs? = nil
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
             hex: String? = nil, reg: String? = nil, typeCode: String? = nil, group: String? = nil,
             dateIs: DateIs? = nil) {
            self.kind = kind; self.number = number; self.date = date; self.callsign = callsign
            self.hex = hex; self.reg = reg; self.typeCode = typeCode; self.group = group
            self.dateIs = dateIs
        }
    }

    /// Which day a flight's date is: at the airport it leaves, or at the one
    /// it arrives at. The person meeting a flight knows the second.
    enum DateIs: String, Codable, CaseIterable { case departure, arrival }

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
        /// How near counts as near, in nm. Nothing means the rules' own
        /// distance (NEAR_DEFAULT_NM).
        var nm: Double? = nil

        init(kind: Kind, unit: String? = nil, name: String? = nil, lat: Double? = nil, lon: Double? = nil,
             nm: Double? = nil) {
            self.kind = kind; self.unit = unit; self.name = name; self.lat = lat; self.lon = lon
            self.nm = nm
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
        // What the rules need to pick up where they left off after the app
        // was closed (#154). All of it stays in this phone's file.
        /// [lat, lon] of `origin` and of `destination` (#162).
        var originPos: [Double]? = nil
        var destinationPos: [Double]? = nil
        /// The route does not fit where the aircraft is: no path is drawn.
        var routeUnconfirmed: Bool? = nil
        /// The person chose this aircraft.
        var confirmed: Bool? = nil
        /// Addresses the person said are not the flight.
        var rejected: [String]? = nil
        /// The last position heard. Flight watches only.
        var last: Heard? = nil
        /// The first airborne position heard.
        var airborneAt: Int? = nil
        /// When it was first heard heading away from its destination.
        var awaySince: Int? = nil
        /// On the ground somewhere that is not the destination, after flying.
        var elsewhere: Bool? = nil
        /// The aircraft was next heard on a later flight: this one is over.
        var over: Bool? = nil
        /// Aircraft watches: when it was last heard inside the distance, and
        /// which visit that was.
        var nearAt: Int? = nil
        var visit: Int? = nil
        /// The moments reached, wanted or not.
        var fired: [Fired]? = nil

        init(hex: String? = nil, reg: String? = nil, callsign: String? = nil, origin: String? = nil,
             destination: String? = nil, state: State? = nil, firstMatchedAt: Int? = nil,
             lastSeenAt: Int? = nil, landedAt: Int? = nil) {
            self.hex = hex; self.reg = reg; self.callsign = callsign; self.origin = origin
            self.destination = destination; self.state = state; self.firstMatchedAt = firstMatchedAt
            self.lastSeenAt = lastSeenAt; self.landedAt = landedAt
        }
    }

    /// A position as it was heard.
    struct Heard: Codable, Equatable {
        var lat: Double
        var lon: Double
        /// Barometric feet; nothing on the ground or when unknown.
        var altFt: Double? = nil
        var ground: Bool
        var gs: Double? = nil
        var track: Double? = nil
        var vrate: Double? = nil
        /// The callsign it showed, upper case with no spaces and no leading
        /// zeros in its number.
        var callsign: String? = nil
        /// When it was there.
        var at: Int
        /// Heard by the radar's own antenna.
        var antenna: Bool
    }

    /// A moment that was reached, and when.
    struct Fired: Codable, Equatable {
        var moment: Moment
        var at: Int
        /// Landed only: false is "probably landed".
        var certain: Bool? = nil
        /// The time was worked out, not seen.
        var timeEstimated: Bool? = nil
        /// Approach only: seconds to arrival then.
        var etaS: Int? = nil
        /// Near, on an aircraft watch: which visit.
        var visit: Int? = nil
    }

    enum State: String, Codable, CaseIterable {
        case waiting, airborne, estimated, approach, landed
        case probablyLanded = "probably_landed", lost
    }
}
