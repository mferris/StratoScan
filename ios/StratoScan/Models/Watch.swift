import Foundation

/// One thing the owner asked to be told about: a flight on a date, one
/// aircraft, a type, or a group of notable aircraft (#153). Kept on this
/// phone (WatchFile) and never sent as it is: the few fields WatchAlertList
/// picks go, sealed, to the phone's one radar, for its screen (#168) and for
/// alerts with the app closed (#159).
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
    /// Flights and aircraft: whether the screen of this phone's radar shows
    /// it (#168). Yes, until the person makes it private.
    var showOnRadar: Bool
    /// 32 random bytes, base64 in the file. Kept with the watch so that
    /// removing a watch removes its secret. Never logged.
    var secret: Data
    /// The owner's own words. Never leaves the phone.
    var note: String?
    /// Filled in later by the rules, once an aircraft matches.
    var matched: Matched?
    /// Flights only: the airline's schedule for this flight, from the relay's
    /// flight lookup (AeroDataBox; docs/flight-lookups.md). It stays on
    /// the phone, but for its two times, which go sealed to the chosen radar
    /// when alerts with the app closed are on (WatchAlertList);
    /// deleted six days after the relay's fetch whatever the role
    /// (FlightSearch.keepSchedule), with the watch, on any unpairing, and
    /// when this phone may no longer look up flights
    /// (WatchTracker.dropSchedules). Shown in the list and on the flight's
    /// page, never drawn on the map. The rules read its times and planned
    /// aircraft to tell which heard aircraft is the flight (docs/watch-rules.md
    /// section 14).
    var schedule: Schedule? = nil
    /// Tell me about delays, gate changes and cancellations. Nothing means on
    /// for on_it and meeting, off for following.
    var scheduleAlerts: Bool? = nil
    /// The last lookup that gave no schedule: when, and why. So a watch with
    /// nothing to show does not ask on every tick. Deleted six days after it
    /// came, as the schedule is.
    var lookup: Lookup? = nil
    /// Aircraft only: made by "Alert me when" after a search that did not
    /// see it (#219), or typed at the radar's screen and not known to the
    /// radar yet, so nothing was known of it then. Such a watch is never
    /// removed, and nothing is said, because its aircraft turns out hidden or
    /// private: that would tell the person the aircraft exists and is near.
    /// It is treated as never seen instead. Missing in older files: no.
    /// The phone's own, never read by the rules.
    var fromSearch: Bool? = nil
    /// Aircraft watches: when the radar last heard it, at any distance: by
    /// its feed, its own record, or an alert it sent. For the list to say;
    /// the rules never read it, and it never leaves this phone.
    var heardAt: Int? = nil
    /// Told about by the radar while the app is closed (#159), once that is
    /// turned on in Settings. Nothing means yes. The phone's own, never read
    /// by the rules and never sent: a watch switched off asks the radar for
    /// no alert, and is left out of its list unless its screen shows it.
    var alertsClosed: Bool? = nil
    /// Added at the screen of that radar, not on this phone (#212): a flight,
    /// an aircraft or a type. The radar's own: it goes when the radar's does, and
    /// taking it off here takes it off everywhere (RadarFlights).
    var fromRadar: FromRadar? = nil

    struct FromRadar: Codable, Equatable {
        var unit: String
        /// The radar's own id for it.
        var id: UUID
    }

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

    /// A lookup that found no schedule. Plain words, not an enum, so a word
    /// from a later build reads as "empty" and the file stays version 1.
    struct Lookup: Codable, Equatable {
        /// Phone time of the answer.
        var at: Int
        /// "empty" (no flight that day) or "far" (further ahead than the
        /// lookups reach); any other word reads as "empty".
        var result: String
    }

    /// The airline's schedule, as the relay trimmed it. Times are Unix
    /// seconds. `status` and `codeshare` are the relay's words, kept as
    /// strings so that a new word never makes the file unreadable.
    struct Schedule: Codable, Equatable {
        /// When the relay got this copy from the flight service (the
        /// answer's `fetched`), never when the phone got it.
        var fetchedAt: Int
        /// "XX 123", as the airline sells it.
        var number: String?
        /// As the answer gave it.
        var callsign: String?
        /// The airline's name.
        var airline: String?
        /// The relay's word; an unknown one reads as "unknown".
        var status: String
        /// operator | marketing | unknown
        var codeshare: String?
        var from: End
        var to: End
        var model: String?
        /// What has been said, so nothing is said twice.
        var told: Told? = nil
        /// A refresh found no leg: the flight may have been dropped.
        var notFoundAt: Int? = nil

        struct End: Codable, Equatable {
            /// IATA, else ICAO.
            var code: String
            var city: String?
            /// IANA time zone name.
            var tz: String?
            /// Minutes from UTC, for when `tz` is missing.
            var offset: Int?
            var sched: Int?
            var revised: Int?
            var terminal: String?
            var gate: String?
            /// Arrival only.
            var belt: String?
            var live: Bool?

            init(code: String, city: String? = nil, tz: String? = nil, offset: Int? = nil, sched: Int? = nil,
                 revised: Int? = nil, terminal: String? = nil, gate: String? = nil, belt: String? = nil,
                 live: Bool? = nil) {
                self.code = code; self.city = city; self.tz = tz; self.offset = offset; self.sched = sched
                self.revised = revised; self.terminal = terminal; self.gate = gate; self.belt = belt
                self.live = live
            }
        }

        struct Told: Codable, Equatable {
            /// The departure delay last told (or shown when added), minutes.
            var delayMin: Int? = nil
            /// The arrival delay last told, for "I'm meeting it".
            var arrDelayMin: Int? = nil
            /// The departure gate last told, or first known.
            var gate: String? = nil
            var cancelled: Bool? = nil
        }

        init(fetchedAt: Int, number: String? = nil, callsign: String? = nil, airline: String? = nil,
             status: String, codeshare: String? = nil, from: End, to: End, model: String? = nil,
             told: Told? = nil, notFoundAt: Int? = nil) {
            self.fetchedAt = fetchedAt; self.number = number; self.callsign = callsign; self.airline = airline
            self.status = status; self.codeshare = codeshare; self.from = from; self.to = to; self.model = model
            self.told = told; self.notFoundAt = notFoundAt
        }

        /// The departure as it now stands: revised, else scheduled.
        var departs: Int? { from.revised ?? from.sched }
        /// The arrival as it now stands: revised, else scheduled.
        var arrives: Int? { to.revised ?? to.sched }
    }
}

extension Watch {
    /// The order the list shows watches in: flights by their day, earliest
    /// first; on the same day by the airline's scheduled departure once a
    /// schedule is known, else by the time the flight is known to have left
    /// (or landed), then by the order they were added. A flight whose day is
    /// the day it arrives counts from that day. Aircraft, types and groups
    /// have no day and keep the order they were added.
    static func chronological(_ a: Watch, _ b: Watch) -> Bool {
        let ka = a.orderKey, kb = b.orderKey
        if ka.day != kb.day { return ka.day < kb.day }
        if ka.time != kb.time { return ka.time < kb.time }
        if a.created != b.created { return a.created < b.created }
        return a.id.uuidString < b.id.uuidString
    }

    private var orderKey: (day: String, time: Int) {
        // No day sorts after every real one ("~" is above every digit).
        let day = target.kind == .flight ? (target.date ?? "~") : "~"
        let m = matched
        let time = (target.kind == .flight ? schedule?.from.sched : nil) ?? m?.firstMatchedAt ?? m?.landedAt ?? Int.max
        return (day, time)
    }
}
