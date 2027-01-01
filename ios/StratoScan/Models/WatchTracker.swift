import Foundation
import Combine
import CryptoKit
import UserNotifications
#if canImport(UIKit)
import UIKit
#endif

/// Keeps the watched flights and aircraft up to date while the app is on
/// screen (#164, #166, #171, #179): after every poll it puts what the app
/// already has to the rules (WatchMatch), saves what changed, keeps each
/// flight's trail, writes what the map draws, and raises a banner when a
/// moment is reached. Nothing here runs with the app closed, and no system
/// notification is raised. What the person's radar told of meanwhile (#159)
/// is taken in before the first tick, so nothing is told twice.
///
/// It reads no clock of its own: `tick` is given the time, and anything
/// that happens between ticks asks `clock`. Nothing about a flight, an
/// aircraft or a note is ever logged.
@MainActor
final class WatchTracker: ObservableObject {
    // Four switches (#150): the
    // first three on, the timed landing notice off.
    /// Ask the relay for the route of a flight that is not on screen.
    static let routeLookupForAbsentFlights = true
    /// Ask the network about areas, to find a flight that is not on screen.
    static let asksNetwork = true
    /// Offer "Alert me when it's near" for an aircraft the radar has identified.
    static let tailWatches = true
    /// One notification at the time a flight should land.
    static let timedLandingNotice = false
    /// Look up a saved flight's airline times while the app is open, when
    /// this phone may (docs/flight-lookups.md). Off keeps stage A exactly.
    static let scheduleLookups = FlightSearch.looksUpTimes

    /// The three-letter codes of the scheduled airlines the app knows, and
    /// their two-character codes. Only these flights are ever asked about
    /// on the network (WatchFlightNumber.isScheduledAirline).
    static let airlines = WatchAirlines.scheduled(Array(AirlineTable.byICAO.keys))
    static let iataToIcao = WatchAirlines.iataToIcao(AirlineTable.byICAO.map { (icao: $0.key, iata: $0.value.iata) })

    /// What a banner is about. The screens put it into words.
    struct Banner: Identifiable, Equatable {
        enum Kind: Equatable {
            /// A moment was reached.
            case moment(Watch.Fired)
            /// A watched aircraft the antenna hears is on the map, outside
            /// its near distance. Quiet, and never recorded.
            case onTheMap
            /// A flight was added at the radar's screen, and this many more with it.
            case added(on: String?, more: Int)
        }
        /// The moment's once-only key, bare; for `onTheMap`, the watch's id
        /// and ":map".
        let id: String
        var watch: UUID
        var kind: Kind
        var hex: String?
        /// The flight as typed, spaced; else the tail; else the address.
        var name: String
        /// The codes of where it flies from and to, when known.
        var origin: String?
        var destination: String?
        /// Heard: how far from the radar. Near: how far from the place.
        var nm: Double?
        /// Near: the radar or the phone.
        var place: Watch.Place.Kind?
        /// Landed: the flight was over before the app was opened.
        var over = false
        /// Approach: the antenna hears it and the destination is within
        /// 30 nm of the radar.
        var heardNearRadar = false
        /// The radar's own alert (#159): its line, as a notification has it.
        var said: String? = nil
    }

    /// An alert from the radar, opened (#159): what it says for the rules
    /// (docs/watch-rules.md, section 6), and its line.
    struct Arrival: Identifiable, Equatable {
        var alert: WatchMatch.Alert
        var text: String
        var name = ""
        var origin: String?
        var destination: String?
        var id: String { alert.key }
    }

    /// The airline's times changed: a delay, a later landing, a new gate or
    /// a cancellation (design 4.3). Said once for each value
    /// (`schedule.told`), never recorded as a moment, and never drawn over
    /// the map: AeroDataBox's data shows only in the list and on the
    /// flight's page (docs/flight-lookups.md). Memory only.
    struct News: Identifiable, Equatable {
        let id: String
        var watch: UUID
        var change: FlightSearch.Change
        /// The flight as typed, spaced.
        var name: String
        /// The schedule as it now stands, for its times in the airport's
        /// own words.
        var schedule: Watch.Schedule?
    }

    /// Why a flight's row says what it says, where the watch itself does
    /// not tell.
    enum Status: Equatable {
        /// Not looked for yet; from this time on.
        case beforeWindow(Int)
        case noRoute
        case looking
        /// The person is asked which aircraft it is (`doubts`).
        case doubtful(WatchMatch.Doubt)
        case found
        /// Its time is over and it was never found.
        case notFound
        /// The public network is switched off.
        case networkOff
        /// Asking is switched off, or the day's cap is used.
        case notAsking
        /// The shared network's allowance is used up for now.
        case allowanceUsed
        /// The relay is busy or cannot be reached.
        case unreachable
        /// Not a scheduled airline's flight: found only on the map.
        case airlineOnly
    }

    /// What is known of a callsign's route, for the add screen.
    enum RouteAnswer {
        /// Routes are not asked for (the switch, the network, or not a
        /// scheduled airline's flight).
        case off
        case asking
        case noRoute
        /// Nothing came back in time.
        case noAnswer
        case stops([FeedRouteStop])
    }

    /// What an aircraft's details may offer for watching it by tail.
    enum TailOffer: Equatable {
        /// Nothing is shown (the switch is off, or the aircraft is hidden).
        case none
        /// "Alert me when it's near".
        case watch
        /// "Stop alerts for this aircraft": the watch to remove, or, for one
        /// saved at the radar's screen, to ask nothing of (`stopAlerts`).
        case stop(UUID)
        /// Only aircraft the radar has identified can be watched for now.
        case notIdentified
        /// "This aircraft can't be watched."
        case refused
    }

    /// The moment now showing.
    @Published private(set) var banner: Banner?
    /// The banner said aloud, and its seconds left: the cards it is among can
    /// move, which draws them anew (#321).
    var bannerTold: (id: Banner.ID, left: Int)?
    /// The aircraft to pick from, for each flight the rules are unsure of.
    @Published private(set) var doubts: [UUID: [WatchAircraft]] = [:]
    @Published private(set) var status: [UUID: Status] = [:]
    /// An aircraft was removed from the list because it can no longer be
    /// watched: said once.
    @Published private(set) var removedNote = false
    /// The watch whose page the list is to open on, when a banner's tap
    /// could not show its flight on the map (it is over, or cannot be
    /// followed). The list takes it and clears it.
    @Published var pageAsked: UUID?
    /// A flight whose airline schedule brought another callsign, and that
    /// callsign: the flight's page says so once ("Air traffic control calls
    /// it ..."), then calls `sawCallsignNews`. Memory only.
    @Published private(set) var callsignNews: [UUID: String] = [:]
    /// What the airline's times have said since the list was last looked
    /// at, newest last: shown at the top of the list and on the flight's
    /// page, never over the map.
    @Published private(set) var news: [News] = []
    /// What the radar told of that no notification showed: listed quietly
    /// as "While you were away" until read.
    @Published private(set) var away: [Arrival] = []
    /// Told the keys of what was read there.
    var awayRead: (([String]) -> Void)?
    /// No tick runs while this is on: the app has just come to the front and
    /// is collecting what the radar told of. Whoever sets it lets it go
    /// within seconds, answer or none (WatchListReporter).
    var held = false

    // ---- its numbers ------------------------------------------------------------

    /// A position alone is saved this often; a state, an aircraft, a moment
    /// or a route at once.
    static let saveEveryS = 60
    /// A trail's file is written this often, and when the app leaves the front.
    static let trailWriteEveryS = 60
    /// How long the add screen waits for a route before it says so (5.3).
    static let routeAnswerWaitS = 15
    /// A flight with no route is asked about again at most this often, and
    /// this many times in a day (the #150 review, F2).
    static let routeRetryEveryS = 3_600
    static let routeRetriesADay = 6
    /// "On approach, picked up by your radar": the destination is this near
    /// the radar.
    static let approachNearRadarNm = 30.0
    /// A flight heard this lately in what the app already has is not asked
    /// about.
    static let heardForFreeS = 60
    /// A flight in the air that no answer has held for this long is silent
    /// by the clock, whatever is still asking about it: twice the slowest
    /// pace a flight in the air is asked about. Where it was last heard
    /// says little by then; it is looked for where it should be.
    static let silentAfterS = 2 * WatchBudget.budgetAloneAirborneS
    /// Flights that are over are dropped from the list this often while the
    /// app stays on screen (the list itself drops them only when it is read).
    static let pruneEveryS = 300
    /// The preferences' three keys: the UTC day, how many questions were
    /// asked on it, and when the last one was. Bare numbers, with nothing of
    /// a flight beside them.
    static let asksDayKey = "stratoscan.watchAsks.day"
    static let asksUsedKey = "stratoscan.watchAsks.used"
    static let asksLastKey = "stratoscan.watchAsks.last"
    /// The tracker's own small file beside the watches: which watch was
    /// being followed, and when each flight's route was last asked for. No
    /// position and no address; out of backups with the folder.
    static let stateName = "tracker.json"
    static let trailsName = "trails"
    /// After a refusal or no answer, the airline's times are not asked for
    /// again for the relay's Retry-After, and never sooner than this.
    static let scheduleWaitMinS = 300
    /// One flight's times are asked for at most this often, whatever the
    /// freshness table says (every ask is a new call to the flight service).
    static let scheduleAskGapS = 300
    /// A flight the flight service could not read, or may not look up, is
    /// not asked about again for this long.
    static let scheduleRefusedHoldS = 86_400
    /// The radar is asked for its trails again no sooner than this.
    static let trailsAskEveryS = 60
    /// How long before its takeoff, or before it was first known, a flight's
    /// time on the ground is taken from the radar.
    static let trailGroundS = 1_800
    /// Unheard by the radar for longer than this, it may have landed and left
    /// again: what comes after is another leg.
    static let trailLegS = 1_800
    /// Posted by PairingStore on any unpairing, and when the relay lists no
    /// radar for this phone: everything from AeroDataBox goes from every
    /// watch (docs/flight-lookups.md).
    static let noPairings = Notification.Name("stratoscan.watches.noPairings")

    private weak var list: WatchList?
    private weak var model: RadarViewModel?
    private let directory: URL
    private let defaults: UserDefaults
    /// The time, in Unix seconds, for what happens between ticks.
    private let clock: () -> Int
    /// The table of groups and private categories.
    var groups: NotableGroups = .shared

    /// Each watch as the rules last left it: newer than the saved list by
    /// up to a minute of positions.
    private var live: [UUID: Watch] = [:]
    /// The list's own copy of each, as last read: one that differs was
    /// changed by somebody else, and is taken as it is.
    private var seen: [UUID: Watch] = [:]
    private var order: [UUID] = []
    private var dirty: Set<UUID> = []
    private var savedAt = 0
    private var prunedAt = 0
    private var doubtWhy: [UUID: WatchMatch.Doubt] = [:]
    /// What the app's own answers held at the last tick.
    private var sky = Sky()
    /// Watches whose aircraft is in what the app already has, lately.
    private var inSky: Set<UUID> = []
    private var queue: [Banner] = []
    /// Moments the radar's alerts have told, by their once-only keys: never
    /// raised here again. Memory only; the reporter keeps the record.
    private var told: Set<String> = []
    /// Moments raised here since the app started.
    private var raised: Set<String> = []
    /// When "is on the map" was last said for a watch. Memory only.
    private var mapSaidAt: [UUID: Int] = [:]
    /// Whether an aircraft watch's aircraft was on the map at the last tick.
    private var wasOnMap: Set<UUID> = []

    private var trails: [UUID: [WatchTrail.Point]] = [:]
    private var trailDirty: Set<UUID> = []
    private var trailWrittenAt = 0
    private var swept: Set<UUID>?
    /// The aircraft of each flight whose trail the radar has filled since the
    /// app last came to the front. Any other flight's is still to be asked for,
    /// however its aircraft was found.
    private var trailsFilled: [UUID: String] = [:]
    private var trailsAskedAt = 0
    /// Asks the radar for its trails of these addresses (LastHeard), which
    /// come back through `radarTrails`.
    var askTrails: ((Set<String>) -> Void)?

    private var budget: WatchBudget
    private var keptCount: (day: Int, used: Int, last: Int?)?
    /// The one question on its way. A test may wait for it.
    private(set) var asking: Task<Void, Never>?
    /// The last question got no answer at all.
    private var unreachable = false

    /// When each callsign's route was asked for from the add screen.
    private var routeAsked: [String: Int] = [:]
    /// Callsigns whose answer the add screen is waiting to hear of.
    private var routeWaiting: Set<String> = []

    /// The one lookup of a flight's times on its way. A test may wait for it.
    private(set) var lookingUp: Task<Void, Never>?
    /// No flight's times are asked for before this: the relay said to wait,
    /// or did not answer. Apart from the network's own waits.
    private var scheduleQuietUntil = 0

    private struct Kept: Codable, Equatable {
        var v = 1
        var follow: UUID?
        var routeAsks: [String: [Int]] = [:]
        /// Flights saved after the person turned the looked-up route down
        /// and chose no airports: no route is taken or asked for them.
        var noRoute: [String]? = nil
        /// When each flight's times were asked for, in the last day.
        var scheduleAsks: [String: [Int]]? = nil
        /// Flights not asked about before a time: the flight service could
        /// not read them, or may not look them up.
        var scheduleHold: [String: Int]? = nil
    }
    private var kept = Kept()
    private var bag: Set<AnyCancellable> = []

    init(directory: URL = WatchFile.defaultDirectory(), defaults: UserDefaults = .standard,
         clock: @escaping () -> Int = { WatchList.now() }) {
        self.directory = directory
        self.defaults = defaults
        self.clock = clock
        budget = WatchBudget(radar: false, now: clock(), day: defaults.object(forKey: Self.asksDayKey) as? Int,
                             used: defaults.object(forKey: Self.asksUsedKey) as? Int ?? 0,
                             last: defaults.object(forKey: Self.asksLastKey) as? Int)
    }

    /// Once, from WatchesHost.
    func attach(list: WatchList, model: RadarViewModel) {
        guard self.list == nil else { return }
        self.list = list
        self.model = model
        let now = clock()
        prunedAt = now
        budget = WatchBudget(radar: model.hasRadar, now: now, day: budget.day, used: budget.used, last: budget.last)
        if let data = try? Data(contentsOf: stateURL), let k = try? JSONDecoder().decode(Kept.self, from: data), k.v == 1 {
            kept = k
        }
        sync()
        sweepTrails(Set(list.watches.map(\.id)))
        // whenever the list changes: trails of flights no longer in it go
        list.$watches.sink { [weak self] watches in self?.sweepTrails(Set(watches.map(\.id))) }.store(in: &bag)
        model.onTick = { [weak self] in self?.tick() }
        // the relay lists no radar for this phone: no flight times any more
        NotificationCenter.default.publisher(for: Self.noPairings)
            .sink { [weak self] _ in self?.dropSchedules() }.store(in: &bag)
        #if canImport(UIKit)
        NotificationCenter.default.publisher(for: UIApplication.willResignActiveNotification)
            .sink { [weak self] _ in self?.leftFront() }.store(in: &bag)
        NotificationCenter.default.publisher(for: UIApplication.didBecomeActiveNotification)
            .sink { [weak self] _ in self?.cameToFront() }.store(in: &bag)
        #endif
        restoreFollow()
        retryRoutes(now: now)
        refresh(now: now)
        askFlightStatus()
    }

    // ---- each tick --------------------------------------------------------------

    /// From the view model's `onTick`, after each poll.
    func tick(now: Int = WatchList.now()) {
        guard let model, !held else { return }
        syncFlightRadar(model)
        // A flight that is over goes while the app stays on screen too.
        if now - prunedAt >= Self.pruneEveryS {
            prunedAt = now
            list?.prune(now: now)
        }
        sync()
        announceRoutes(now: now)
        guard !order.isEmpty else {
            if !model.watchMarks.isEmpty { model.watchMarks = [] }
            keepFollowed(nil)
            return
        }
        sky = look(model)
        var urgent = fillRoutes(model)
        if learnTails() { urgent = true }
        var seenNow: Set<UUID> = []
        for id in order {
            guard let w = live[id] else { continue }
            // Silent by the clock when something looked where it should be,
            // when nothing is going to look, or when no answer has held it
            // for a long while (the app was away, or the network could not
            // be asked): then "in the air" would stand for ever.
            if frame(w, in: sky, now: now, heard: &seenNow, missed: {
                self.lookedAndMissed($0, at: $1, model: model) || !self.isLookedFor($0, now: now, model: model)
                    || self.unheardLong($0, now: now)
            }) { urgent = true }
        }
        inSky = seenNow
        onTheMap(model, now: now)
        if dropOldSchedules(now: now) { urgent = true }
        save(now: now, urgent: urgent)
        askTrailsIfDue(now: now)
        writeTrails(now: now)
        refresh(now: now)
        keepFollowed(order.first { id in live[id].flatMap(hex(of:)).map { $0 == model.followHex } ?? false })
        askIfDue(now: now)
        lookUpIfDue(now: now)
    }

    /// An aircraft kept by its tail number alone (#219: a search that did
    /// not see it) takes the address of the aircraft with that tail that the
    /// radar itself has identified, and is matched by that address from then
    /// on, by the same rules as any other. One made from a search whose
    /// aircraft may not be watched is left as it was, as if never seen
    /// (`unseen`); any other that may not be watched goes. True when
    /// something changed.
    private func learnTails() -> Bool {
        var changed = false
        for id in order {
            guard var w = live[id], w.target.kind == .aircraft, (w.target.hex ?? "").isEmpty,
                  let reg = w.target.reg.map(Self.tailKey), !reg.isEmpty,
                  let hex = sky.byReg[reg], let r = sky.byHex[hex], r.labelled, !unseen(w, r) else { continue }
            changed = true
            if WatchMatch.refused(w, r, groups: groups) { remove(id); continue }
            w.target.hex = hex
            live[id] = w
            dirty.insert(id)
        }
        return changed
    }

    /// A watch made from a search that did not see its aircraft (#219) and
    /// an aircraft that turns out hidden or private, by anybody's word: for
    /// that watch it is never seen. No match, no alert, no mark on the map,
    /// and the watch stays with nothing said, so the list never tells the
    /// person that a hidden aircraft exists or is near.
    private func unseen(_ w: Watch, _ r: WatchAircraft) -> Bool {
        w.fromSearch == true && (WatchRules.isHidden(dbFlags: r.dbFlags) || WatchMatch.refused(w, r, groups: groups))
    }

    /// What the app's own answers hold of the aircraft the watches care
    /// about: one record for an address, the newest.
    private struct Sky {
        var byHex: [String: WatchAircraft] = [:]
        /// A callsign in normal form, and the addresses showing it.
        var byCallsign: [String: [String]] = [:]
        /// Addresses the radar's own feed holds.
        var onRadar: Set<String> = []
        /// A tail number (tailKey) and the address showing it (#219).
        var byReg: [String: String] = [:]
    }

    /// A tail number as it is compared: capitals, no spaces or dashes.
    static func tailKey(_ s: String) -> String { WatchMatch.unspaced(s, also: "-").uppercased() }

    /// An aircraft on screen, as the rules see it.
    static func aircraft(_ p: PlaneState) -> WatchAircraft {
        let ground = p.alt.isGround
        // On the ground a position that has not changed is still where it
        // is: when it was last in an answer. In the air: when it was there.
        let heard = ground ? p.lastSeen : (p.fixAt ?? p.lastSeen)
        var a = WatchAircraft(hex: p.hex.lowercased(), at: Int(heard.timeIntervalSince1970.rounded()),
                              antenna: !p.isNetwork, labelled: p.fromFeed)
        if !p.cs.isEmpty, p.cs.lowercased() != a.hex { a.flight = p.cs }
        a.reg = p.reg
        a.lat = p.lat
        a.lon = p.lon
        a.altFt = p.alt.feetValue
        a.ground = ground
        a.gs = p.speed
        a.track = p.realHdg
        a.vrate = p.vrate
        a.dbFlags = p.dbFlags
        a.group = p.rare?.group
        a.isPrivate = p.rare?.isPrivate
        a.category = p.notable?.category
        return a
    }

    private func look(_ model: RadarViewModel) -> Sky {
        var hexes: Set<String> = []
        var callsigns: Set<String> = []
        var letters: Set<String> = []
        // aircraft kept by their tail number alone (#219)
        var regs: Set<String> = []
        for id in order {
            guard let w = live[id] else { continue }
            switch w.target.kind {
            case .flight:
                // A flight that is over is still looked at for one thing:
                // whether its aircraft has turned out hidden.
                if isOver(w) {
                    if let h = hex(of: w) { hexes.insert(h) }
                    continue
                }
                hexes.formUnion(w.matched?.rejected ?? [])
                if let h = hex(of: w) {
                    hexes.insert(h)
                } else {
                    if let cs = w.target.callsign, !cs.isEmpty {
                        let normal = WatchMatch.normalCallsign(cs)
                        callsigns.insert(normal)
                        letters.insert(String(normal.prefix(3)))
                    }
                }
            case .aircraft:
                if let h = w.target.hex, !h.isEmpty {
                    hexes.insert(h.lowercased())
                } else if let r = w.target.reg.map(Self.tailKey), !r.isEmpty {
                    regs.insert(r)
                }
            case .type, .group:
                break
            }
        }
        var sky = Sky()
        guard !hexes.isEmpty || !callsigns.isEmpty || !regs.isEmpty else { return sky }
        func take(_ p: PlaneState, radar: Bool) {
            let hex = p.hex.lowercased()
            var wanted = hexes.contains(hex)
            if !wanted, !callsigns.isEmpty, letters.contains(String(p.cs.prefix(3)).uppercased()) {
                wanted = callsigns.contains(WatchMatch.normalCallsign(p.cs))
            }
            if !wanted, !regs.isEmpty, let r = p.reg { wanted = regs.contains(Self.tailKey(r)) }
            guard wanted else { return }
            if radar { sky.onRadar.insert(hex) }
            var a = Self.aircraft(p)
            if let b = sky.byHex[hex] {
                // one record for an address: the newer position, with what
                // either says of who it is and whether it is hidden
                let newer = (a.lat != nil && a.lon != nil) && (b.lat == nil || b.lon == nil || a.at > b.at)
                var best = newer ? a : b
                let other = newer ? b : a
                if WatchRules.isHidden(dbFlags: other.dbFlags) { best.dbFlags = other.dbFlags }
                if other.labelled, !best.labelled {
                    best.labelled = true
                    best.group = other.group
                    best.isPrivate = other.isPrivate
                    best.category = other.category
                }
                if best.reg == nil { best.reg = other.reg }
                a = best
            }
            sky.byHex[hex] = a
        }
        for p in model.planes.values { take(p, radar: true) }
        for p in model.viewNetwork.values { take(p, radar: false) }
        for p in model.nearMe.values { take(p, radar: false) }
        #if PUBLIC_BUILD
        // Left out of the lists above, so said here: a watch must still let it go.
        for h in hexes where PublicBuild.isKnownHidden(h) {
            sky.byHex[h] = WatchAircraft(hex: h, at: 0, antenna: false, labelled: false, dbFlags: WatchRules.hiddenMask)
        }
        #endif
        for (hex, a) in sky.byHex {
            if let flight = a.flight { sky.byCallsign[WatchMatch.normalCallsign(flight), default: []].append(hex) }
            if let r = a.reg, !r.isEmpty, a.labelled { sky.byReg[Self.tailKey(r)] = hex }
        }
        return sky
    }

    /// One frame for one watch against what one answer holds. `missed` says
    /// whether the answer looked where the flight should be: only then is a
    /// flight that is not in it taken as silent (4.4). True when something
    /// that must be saved at once changed.
    @discardableResult
    private func frame(_ w: Watch, in sky: Sky, now: Int, heard: inout Set<UUID>,
                       missed: (Watch, [Double]) -> Bool) -> Bool {
        let places = WatchPlaces(radar: radarPlace, me: model.flatMap { $0.me }.map { [$0.lat, $0.lon] })
        switch w.target.kind {
        case .flight:
            guard w.matched != nil else { return false }
            if isOver(w) {
                // Over, and its aircraft may no longer be watched: the rules
                // take it back to the route alone, so nothing of it is kept.
                guard let hex = hex(of: w), let r = sky.byHex[hex], WatchMatch.refused(w, r, groups: groups) else { return false }
                return take(WatchMatch.step(w, aircraft: [r], places: places, groups: groups, now: now),
                            was: w, records: [r], now: now)
            }
            let turnedDown = (w.matched?.rejected ?? []).compactMap { sky.byHex[$0] }
            if let hex = hex(of: w) {
                let last = w.matched?.last
                if let r = sky.byHex[hex] {
                    if now - r.at <= WatchMatch.matchStaleS { heard.insert(w.id) }
                    let newer = r.lat != nil && r.lon != nil && (last.map { r.at > $0.at } ?? true)
                    if newer || WatchMatch.refused(w, r, groups: groups) {
                        return take(WatchMatch.step(w, aircraft: [r] + turnedDown, places: places, groups: groups, now: now),
                                    was: w, records: [r], now: now)
                    }
                }
                // Not in this answer. Silent only when the answer looked
                // where it should be by now.
                guard let last, !last.ground else {
                    // In the air by an alert's word alone: no place to look
                    // at, so only the clock counts.
                    return take(WatchMatch.step(w, aircraft: [], places: places, groups: groups, now: now),
                                was: w, records: [], now: now)
                }
                let place = WatchMatch.estimate(last: last, destination: w.matched?.destinationPos,
                                                turnedAway: WatchMatch.turnedAway(w), now: now)
                guard missed(w, place) else { return false }
                return take(WatchMatch.step(w, aircraft: [], places: places, groups: groups, now: now),
                            was: w, records: [], now: now)
            }
            let cs = w.target.callsign.flatMap { $0.isEmpty ? nil : $0 }
            // Only the person's callsign picks an aircraft: nothing of a
            // flight lookup ever does (docs/watch-rules.md, section 14).
            guard let cs else { return false }
            var showing = (sky.byCallsign[WatchMatch.normalCallsign(cs)] ?? []).compactMap { sky.byHex[$0] }
            showing.sort { $0.hex < $1.hex }
            let records = showing + turnedDown.filter { r in !showing.contains { $0.hex == r.hex } }
            if records.isEmpty {
                // those it was unsure of are gone: nothing to pick from
                if let offered = doubts[w.id], offered.allSatisfy({ now - $0.at > WatchMatch.matchStaleS }) { doubt(w.id, nil, nil) }
                return false
            }
            let urgent = take(WatchMatch.step(w, aircraft: records, places: places, groups: groups, now: now),
                              was: w, records: records, now: now)
            // found in this answer: it is in hand, as any flight heard in it
            if let found = live[w.id].flatMap(hex(of:)), let r = sky.byHex[found], now - r.at <= WatchMatch.matchStaleS {
                heard.insert(w.id)
            }
            return urgent
        case .aircraft:
            guard let hex = w.target.hex?.lowercased(), let r = sky.byHex[hex] else { return false }
            // made from a search: a hidden or private one is never seen (#219)
            if unseen(w, r) { return false }
            // Hidden by anybody's word: it goes, labelled or not.
            if !r.labelled {
                guard WatchRules.isHidden(dbFlags: r.dbFlags) else { return false }
                remove(w.id)
                return true
            }
            var w = w
            if r.antenna, r.at - (w.heardAt ?? 0) >= Self.saveEveryS {
                w.heardAt = r.at
                live[w.id] = w
                dirty.insert(w.id)
            }
            return take(WatchMatch.step(w, aircraft: [r], places: places, groups: groups, now: now),
                        was: w, records: [r], now: now)
        case .type, .group:
            return false
        }
    }

    /// What one frame worked out, put in place: the watch, its trail, the
    /// aircraft to pick from and the banners. True when it must be saved now.
    private func take(_ step: WatchMatch.Step, was: Watch, records: [WatchAircraft], now: Int) -> Bool {
        let id = was.id
        if step.remove {
            remove(id)
            return true
        }
        let new = step.watch
        var urgent = false
        if new != was {
            live[id] = new
            dirty.insert(id)
            urgent = Self.withoutPosition(new) != Self.withoutPosition(was)
        }
        if new.target.kind == .flight {
            let before = hex(of: was), after = hex(of: new)
            if before != nil, after == nil {
                // it turned out hidden or private: nothing of it is kept
                dropped(id)
            } else if let after {
                if before == nil { seedTrail(id, hex: after) }
                if let last = new.matched?.last, last != was.matched?.last { addToTrail(id, last) }
            }
            switch step.found {
            case .doubtful(let hexes, let why) where after == nil:
                doubt(id, hexes.compactMap { h in records.first { $0.hex == h } }, why)
            case .match:
                doubt(id, nil, nil)
            default:
                if after != nil { doubt(id, nil, nil) }
            }
        }
        for fired in step.alerts {
            let b = banner(for: fired, of: new, record: records.first)
            guard !told.contains(b.id) else { continue }      // the radar's alert told it
            raise(b)
        }
        return urgent
    }

    // ---- what the radar told of with the app closed (#159) -----------------------

    enum Telling {
        /// A notification said it already.
        case told
        /// Nothing did, and it is not news any more: listed.
        case quietly
        /// The app is open, or it only just happened: a banner, unless this
        /// tracker raised the moment itself.
        case banner
    }

    /// Bring the list up to date from the radar's alerts, oldest first. Their
    /// moments are not raised again. Returns the keys that are settled:
    /// saved, or for no watch in the list; the rest are to be passed again.
    /// While the list is a newer build's or could not be read, a watch that
    /// is not in it may well exist: nothing is settled.
    @discardableResult
    func take(_ arrivals: [(Arrival, Telling)]) -> Set<String> {
        guard let list, !arrivals.isEmpty else { return [] }
        let now = clock()
        sync()
        var about: [String: UUID] = [:]
        for (a, how) in arrivals.sorted(by: { ($0.0.alert.at, $0.0.id) < ($1.0.alert.at, $1.0.id) }) {
            let id = a.alert.watch
            var mine = true
            if let was = live[id] {
                if let new = WatchMatch.applying(a.alert, to: was, hmac: Self.hmac) {
                    if new != was {
                        live[id] = new
                        dirty.insert(id)
                        if hex(of: was) == nil, hex(of: new) != nil { doubt(id, nil, nil) }
                    }
                    about[a.id] = id
                } else {
                    // edited since, or the person said it is another aircraft
                    mine = false
                }
            }
            if mine {
                switch how {
                case .told: break
                case .quietly: if !told.contains(a.id), !raised.contains(a.id), !away.contains(where: { $0.id == a.id }) { away.append(a) }
                case .banner: if !told.contains(a.id), !raised.contains(a.id) { raise(banner(for: a)) }
                }
            }
            told.insert(a.id)
        }
        save(now: now, urgent: true)
        refresh(now: now)
        guard !list.readOnly else { return [] }
        return Set(arrivals.map(\.0.id).filter { key in about[key].map { !dirty.contains($0) } ?? true })
    }

    /// Alerts told before: their moments are not raised again.
    func tell(_ keys: [String]) { told.formUnion(keys) }

    private func banner(for a: Arrival) -> Banner {
        let fired = Watch.Fired(moment: a.alert.moment, at: a.alert.at, certain: a.alert.certain,
                                timeEstimated: a.alert.timeEstimated, etaS: a.alert.etaS)
        return Banner(id: a.id, watch: a.alert.watch, kind: .moment(fired), hex: a.alert.hex, name: a.name,
                      origin: a.origin, destination: a.destination, said: a.text)
    }

    func dismissAway() {
        let keys = away.map(\.id)
        away = []
        awayRead?(keys)
    }

    /// When the radar heard aircraft while the app was not looking, by
    /// address (LastHeard). `cleared`: whoever says so leaves out hidden and
    /// private aircraft. A watch made from a search takes only that, so the
    /// list never tells that a hidden aircraft was near (#219). Nothing is
    /// raised.
    func heard(_ times: [String: Int], cleared: Bool) {
        guard list != nil, !times.isEmpty else { return }
        let now = clock()
        sync()
        var changed = false
        for id in order {
            guard var w = live[id], w.target.kind == .aircraft, cleared || w.fromSearch != true,
                  let hex = w.target.hex?.lowercased(), let at = times[hex].map({ min($0, now) }),
                  at > (w.heardAt ?? 0) else { continue }
            w.heardAt = at
            live[id] = w
            dirty.insert(id)
            changed = true
        }
        if changed { save(now: now, urgent: true) }
    }

    /// The addresses of the saved aircraft.
    var aircraftKept: Set<String> {
        Set(order.compactMap { live[$0] }.filter { $0.target.kind == .aircraft }
            .compactMap { $0.target.hex?.lowercased() }.filter { !$0.isEmpty })
    }

    /// A watch without what changes at every position: what is left is
    /// saved as soon as it changes.
    private static func withoutPosition(_ w: Watch) -> Watch {
        var w = w
        w.matched?.last = nil
        w.matched?.lastSeenAt = nil
        w.matched?.nearAt = nil
        return w
    }

    /// Whether something the app is already doing looked where a flight
    /// should be, and did not find it there.
    private func lookedAndMissed(_ w: Watch, at place: [Double], model: RadarViewModel) -> Bool {
        // the follow is looking for it where it should be
        if let hex = hex(of: w), model.followHex == hex, model.followSearching { return true }
        // inside the radar's own ring, which the radar answers for
        if let radar = radarPlace, model.connected || model.isDemo,
           WatchMatch.distanceNm(radar, place) <= model.ringNm { return true }
        // under the view's own question, answered lately
        return model.networkOn && !model.isDemo && !model.networkPaused
            && model.viewCovers(Coordinate(lat: place[0], lon: place[1]), reach: 1)
    }

    /// Whether anything will ask the network about this flight: the
    /// tracker's own questions, or the follow's.
    private func isLookedFor(_ w: Watch, now: Int, model: RadarViewModel) -> Bool {
        if let hex = hex(of: w), model.followHex == hex { return true }
        return asks(model) && isScheduled(w) && !cancelled(w) && !budget.capReached(now: now)
            && !WatchSearch.waiting(w, now: now).isEmpty
    }

    /// No answer has held this flight for so long that where it was last
    /// heard is no place to keep asking about.
    private func unheardLong(_ w: Watch, now: Int) -> Bool {
        guard let heard = w.matched?.lastSeenAt ?? w.matched?.last?.at else { return false }
        return now - heard > Self.silentAfterS
    }

    private var radarPlace: [Double]? {
        guard let model, model.hasRadar || model.isDemo, let home = model.home else { return nil }
        return [home.lat, home.lon]
    }

    private func hex(of w: Watch) -> String? {
        guard let h = w.matched?.hex, !h.isEmpty else { return nil }
        return h
    }

    /// A flight that will never be matched or followed again.
    private func isOver(_ w: Watch) -> Bool {
        w.matched?.state == .landed || w.matched?.over == true
    }

    // ---- the list ---------------------------------------------------------------

    /// A watch as the rules last left it: newer than the saved list's copy
    /// by up to a minute of positions.
    func current(_ id: UUID) -> Watch? {
        live[id] ?? list?.watches.first { $0.id == id }
    }

    /// Take in what the list holds: a watch that is gone is let go, and one
    /// somebody else changed is taken as it now is.
    private func sync() {
        guard let list else { return }
        let watches = list.watches
        if watches.count != seen.count || !watches.allSatisfy({ seen[$0.id] != nil }) {
            let ids = Set(watches.map(\.id))
            for id in Array(seen.keys) where !ids.contains(id) { forget(id) }
        }
        for w in watches where seen[w.id] != w {
            seen[w.id] = w
            live[w.id] = w
            dirty.remove(w.id)
        }
        let ids = watches.map(\.id)
        if ids != order { order = ids }
    }

    private func save(now: Int, urgent: Bool) {
        guard !dirty.isEmpty, let list, urgent || now - savedAt >= Self.saveEveryS else { return }
        savedAt = now
        guard list.update(all: dirty.compactMap { live[$0] }) else { return }
        for w in list.watches where dirty.contains(w.id) {
            seen[w.id] = w
            live[w.id] = w
        }
        dirty = []
    }

    /// One watch changed by the person, saved now. False when it was not.
    private func put(_ w: Watch, dbFlags: Int? = nil, rarePrivate: Bool? = nil, category: String? = nil,
                     checked: Bool = false) -> Bool {
        guard let list, list.update(w, dbFlags: dbFlags, rarePrivate: rarePrivate, category: category,
                                    groups: checked ? groups : nil) else { return false }
        if let saved = list.watches.first(where: { $0.id == w.id }) {
            seen[w.id] = saved
            live[w.id] = saved
        }
        dirty.remove(w.id)
        return true
    }

    /// The flights and aircraft added at the radar's screen, for
    /// WatchListReporter. False when it was not saved, or there is no list yet.
    func adopt(add: [Watch], drop: Set<UUID>, tell: [UUID: [Watch.Moment]] = [:], change: [Watch] = []) -> Bool {
        guard list?.adopt(add: add, drop: drop, tell: tell, change: change) == true else { return false }
        if !tell.isEmpty || !change.isEmpty { sync() }     // the next list goes by the copies here
        return true
    }

    /// Flights somebody added at the radar's screen have just come in.
    func tellAdded(_ added: [Watch], on radar: String?) {
        guard let w = added.first else { return }
        raise(Banner(id: w.id.uuidString + ":added", watch: w.id, kind: .added(on: radar, more: added.count - 1), name: name(of: w)))
    }

    /// Everything the person saved made private, for WatchListReporter. False
    /// when it was not saved.
    func keepPrivate() -> Bool {
        guard list?.keepPrivate() == true else { return false }
        sync()          // an older copy here would show it again
        return true
    }

    private func remove(_ id: UUID) {
        list?.remove(id, by: .itself)
        // gone from the list: said once. (A list that cannot be written
        // keeps it, and it is tried again.)
        if list?.watches.contains(where: { $0.id == id }) == false {
            forget(id)
            if !removedNote { removedNote = true }
        }
    }

    /// A watch is gone: everything kept of it goes too.
    private func forget(_ id: UUID) {
        if let w = live[id] ?? seen[id] { dropNotice(of: w) }
        dropBanners(of: id)
        live[id] = nil
        seen[id] = nil
        dirty.remove(id)
        doubt(id, nil, nil)
        if status[id] != nil { status[id] = nil }
        trails[id] = nil
        trailDirty.remove(id)
        trailsFilled[id] = nil
        deleteTrail(id)
        budget.forget(id)
        inSky.remove(id)
        mapSaidAt[id] = nil
        wasOnMap.remove(id)
        if callsignNews[id] != nil { callsignNews[id] = nil }
        let key = id.uuidString
        if kept.routeAsks[key] != nil || kept.noRoute?.contains(key) == true
            || kept.scheduleAsks?[key] != nil || kept.scheduleHold?[key] != nil {
            kept.routeAsks[key] = nil
            keepRoute(id)
            forgetScheduleAsks(id)
            writeKept()
        }
    }

    /// A flight's aircraft was dropped (hidden, "Not this aircraft", or the
    /// flight was edited): its trail and its questions go.
    private func dropped(_ id: UUID) {
        if let w = live[id] { dropNotice(of: w) }
        dropBanners(of: id)
        trails[id] = nil
        trailDirty.remove(id)
        trailsFilled[id] = nil
        deleteTrail(id)
        budget.forget(id)
        inSky.remove(id)
        doubt(id, nil, nil)
    }

    /// A watch is gone, or its aircraft was dropped: nothing more is said
    /// of it, showing or waiting.
    private func dropBanners(of id: UUID) {
        queue.removeAll { $0.watch == id }
        if banner?.watch == id { dismissBanner() }
        if news.contains(where: { $0.watch == id }) { news.removeAll { $0.watch == id } }
    }

    private func doubt(_ id: UUID, _ offered: [WatchAircraft]?, _ why: WatchMatch.Doubt?) {
        let offered = offered?.isEmpty == false ? offered : nil
        if doubts[id] != offered { doubts[id] = offered }
        doubtWhy[id] = offered == nil ? nil : why
    }

    // ---- what the person does ---------------------------------------------------

    /// The pick screen: this aircraft is the flight, or (nil) none of these.
    /// False when it was not saved.
    @discardableResult
    func choose(_ watch: UUID, hex: String?) -> Bool {
        guard var w = current(watch), w.target.kind == .flight, self.hex(of: w) == nil,
              let offered = doubts[watch] else { return false }
        var m = w.matched ?? Watch.Matched()
        let now = clock()
        guard let hex else {
            // none of these: they are not offered again
            var turned = m.rejected ?? []
            for a in offered where !turned.contains(a.hex) { turned.append(a.hex) }
            m.rejected = turned
            w.matched = m
            guard put(w) else { return false }
            doubt(watch, nil, nil)
            refresh(now: now)
            return true
        }
        guard let a = offered.first(where: { $0.hex == hex }) else { return false }
        m.hex = a.hex
        if let reg = a.reg, !reg.isEmpty { m.reg = reg }
        m.callsign = a.flight.map(WatchMatch.normalCallsign)
        m.firstMatchedAt = now
        m.confirmed = true
        m.state = .waiting
        w.matched = m
        guard put(w, dbFlags: a.dbFlags, rarePrivate: a.isPrivate, category: a.category, checked: true),
              let saved = live[watch] else { return false }
        doubt(watch, nil, nil)
        seedTrail(watch, hex: a.hex)
        // where it was when it was offered is its first position
        let places = WatchPlaces(radar: radarPlace, me: model.flatMap { $0.me }.map { [$0.lat, $0.lon] })
        let urgent = take(WatchMatch.step(saved, aircraft: [a], places: places, groups: groups, now: now),
                          was: saved, records: [a], now: now)
        save(now: now, urgent: urgent)
        refresh(now: now)
        return true
    }

    /// "Not this aircraft": the matched aircraft is not the flight. False
    /// when it was not saved.
    @discardableResult
    func reject(_ watch: UUID) -> Bool {
        guard var w = current(watch), w.target.kind == .flight, let old = w.matched, let hex = hex(of: w) else { return false }
        var m = Self.routeAlone(old)
        m.rejected = (old.rejected ?? []).filter { $0 != hex } + [hex]
        w.matched = m
        guard put(w) else { return false }
        dropped(watch)
        if model?.followHex == hex { model?.stopFollowing() }
        refresh(now: clock())
        return true
    }

    /// What is left of a match when its aircraft is dropped: the route.
    private static func routeAlone(_ m: Watch.Matched) -> Watch.Matched {
        var bare = Watch.Matched(origin: m.origin, destination: m.destination)
        bare.originPos = m.originPos
        bare.destinationPos = m.destinationPos
        bare.routeUnconfirmed = m.routeUnconfirmed
        return bare
    }

    /// "Look again": the first look, once more, and the route asked for
    /// again when the flight has none. False when nothing was started: it
    /// was run less than ten minutes ago, or nothing is asked.
    @discardableResult
    func lookAgain(_ watch: UUID) -> Bool {
        let now = clock()
        sync()
        let routes = retryRoutes(now: now, only: watch)
        guard let model, asks(model), live[watch] != nil else { return routes }
        return budget.lookAgain(watch, now: now) || routes
    }

    /// Whether "Look again" can do anything for this flight: where it is
    /// is not known yet, and the network may be asked about it or for its route.
    /// With both switches off it never can, and the button is not shown.
    func canLookAgain(_ watch: UUID) -> Bool {
        guard let model, let w = current(watch), w.target.kind == .flight, hex(of: w) == nil || w.matched?.last == nil,
              isScheduled(w) else { return false }
        if asks(model), !WatchSearch.firstLook(w, now: clock()).isEmpty { return true }
        guard w.matched?.destinationPos == nil, w.matched?.originPos == nil, let callsign = w.target.callsign else { return false }
        return routesAsked(for: WatchMatch.normalCallsign(callsign))
    }

    /// The address a watch is followed by, when it has one.
    private func address(of w: Watch) -> String? {
        let address = w.target.kind == .flight ? hex(of: w) : w.target.hex?.lowercased()
        guard let address, !address.isEmpty else { return nil }
        return address
    }

    /// Whether `open` would show this watch on the map: its aircraft is in
    /// an answer the app has, or it is a scheduled airline's flight still on
    /// its way that the network can be asked about from where it was last
    /// heard. Any other flight is never searched for (F5). Nor is one that
    /// is lost: its follow is given up as any other once quiet, so it ended
    /// on the next poll, with the buttons on its row (#314).
    func canOpen(_ watch: UUID) -> Bool {
        guard let model, let w = current(watch), let address = address(of: w), !model.isHidden(address) else { return false }
        if model.plane(address) != nil { return true }
        return isScheduled(w) && !isOver(w) && w.matched?.state != .probablyLanded && w.matched?.state != .lost
            && followFix(w) != nil
            && model.networkOn && !model.isDemo
    }

    /// Follow it and show its details. False when it could not be shown on
    /// the map: the screens then open its page.
    @discardableResult
    func open(_ watch: UUID) -> Bool {
        guard follow(watch) else { return false }
        if let model, let h = model.followHex, model.plane(h) != nil { model.selectedHex = h }
        return true
    }

    /// Follow it, with the view on it and its details left closed: a tap on
    /// its row over the map, to go from one flight to another (#259).
    @discardableResult
    func follow(_ watch: UUID) -> Bool {
        guard let model, canOpen(watch), let w = current(watch), let address = address(of: w) else { return false }
        model.leaveTogether()       // before followFix, which copies the range
        if model.plane(address) != nil {
            model.follow(address)
            return model.followHex == address
        }
        guard let fix = followFix(w) else { return false }
        return model.followWatched(fix)
    }

    /// Where a watched flight was last heard, for following it from there.
    private func followFix(_ w: Watch) -> RadarViewModel.FollowedFix? {
        guard let model, let hex = hex(of: w), let last = w.matched?.last else { return nil }
        let at = Date(timeIntervalSince1970: TimeInterval(last.at))
        return RadarViewModel.FollowedFix(hex: hex, cs: w.matched?.callsign ?? w.target.callsign ?? hex.uppercased(),
                                          lat: last.lat, lon: last.lon, track: last.track,
                                          speed: last.ground ? nil : last.gs, at: at, seenAt: at,
                                          searchingSince: nil, rangeNm: model.rangeNm, centred: true)
    }

    /// What the map draws for this watch, when it has anything to draw.
    func mark(of watch: UUID) -> WatchMark? {
        model?.watchMarks.first { $0.id == watch }
    }

    /// Save a watch the person edited. A change of number, date or airports
    /// drops its aircraft, and it is looked for again, with a new secret: a
    /// moment of the flight it was never counts as one of the flight it is
    /// now. False when it could not be saved.
    @discardableResult
    func edited(_ watch: Watch) -> Bool {
        guard let old = current(watch.id) else { return false }
        var w = watch
        let route: (Watch.Matched?) -> [String?] = { [$0?.origin, $0?.destination] }
        let places: (Watch.Matched?) -> [[Double]?] = { [$0?.originPos, $0?.destinationPos] }
        let again = w.target != old.target || route(w.matched) != route(old.matched)
            || places(w.matched) != places(old.matched)
        if again {
            // looked for afresh: the route as edited, and nothing else
            w.matched = w.matched.map(Self.routeAlone)
            guard let secret = WatchList.randomBytes(WatchRules.secretBytes),
                  secret.count == WatchRules.secretBytes else { return false }
            w.secret = secret
        } else {
            // what the rules know is newer than the screen's copy
            w.matched = old.matched
            w.secret = old.secret
        }
        if w.target != old.target {
            // another flight: the old one's schedule says nothing of it
            w.schedule = nil
            w.lookup = nil
        } else {
            // the tracker's copy is newer than the screen's
            w.schedule = old.schedule
            w.lookup = old.lookup
        }
        guard put(w) else { return false }
        if w.target != old.target {
            forgetScheduleAsks(w.id)
            writeKept()
        }
        // another flight: a route turned down for the old one says nothing of it
        if w.target != old.target, kept.noRoute?.contains(w.id.uuidString) == true {
            keepRoute(w.id)
            writeKept()
        }
        if again {
            dropped(w.id)
            if let hex = hex(of: old), model?.followHex == hex { model?.stopFollowing() }
        }
        refresh(now: clock())
        return true
    }

    func dismissBanner() {
        banner = queue.isEmpty ? nil : queue.removeFirst()
    }

    /// The airline's news, read: one item, a flight's, or all of it.
    func dismissNews(_ id: String? = nil, of watch: UUID? = nil) {
        if let id { news.removeAll { $0.id == id } } else if let watch { news.removeAll { $0.watch == watch } } else { news = [] }
    }

    func dismissRemovedNote() {
        removedNote = false
    }

    // ---- banners (#166) ---------------------------------------------------------

    nonisolated static func hmac(_ key: Data, _ message: Data) -> Data {
        Data(HMAC<SHA256>.authenticationCode(for: message, using: SymmetricKey(data: key)))
    }

    private func name(of w: Watch) -> String {
        switch w.target.kind {
        case .flight:
            return WatchFlightNumber.display(w.target.number ?? w.target.callsign ?? "")
        default:
            if let reg = w.target.reg ?? w.matched?.reg, !reg.isEmpty { return reg }
            return (w.target.hex ?? "").uppercased()
        }
    }

    private func banner(for fired: Watch.Fired, of w: Watch, record: WatchAircraft?) -> Banner {
        let m = w.matched
        let hex = w.target.kind == .flight ? m?.hex : w.target.hex?.lowercased()
        let key = WatchMatch.momentKey(secret: w.secret, moment: fired.moment, hex: hex ?? "", at: fired.at, hmac: Self.hmac)
        var b = Banner(id: key, watch: w.id, kind: .moment(fired), hex: hex, name: name(of: w),
                       origin: m?.origin, destination: m?.destination)
        let radar = radarPlace
        // where it is: a flight's last position, an aircraft's record
        let at: [Double]? = m?.last.map { [$0.lat, $0.lon] }
            ?? record.flatMap { r in r.lat.flatMap { lat in r.lon.map { [lat, $0] } } }
        switch fired.moment {
        case .heard:
            if let radar, let at { b.nm = WatchMatch.distanceNm(radar, at) }
        case .near:
            b.place = w.place.kind
            let here = w.place.kind == .radar ? radar : model.flatMap { $0.me }.map { [$0.lat, $0.lon] }
            if let here, let at { b.nm = WatchMatch.distanceNm(here, at) }
        case .approach:
            if let radar, let dest = m?.destinationPos, m?.last?.antenna == true {
                b.heardNearRadar = WatchMatch.distanceNm(radar, dest) <= Self.approachNearRadarNm
            }
        case .landed:
            b.over = m?.over == true
        case .tookOff:
            break
        }
        return b
    }

    private func raise(_ b: Banner) {
        guard banner?.id != b.id, !queue.contains(where: { $0.id == b.id }) else { return }
        if case .moment = b.kind { raised.insert(b.id) }
        if banner == nil { banner = b } else { queue.append(b) }
    }

    /// "Is on the map" (#179): a watched aircraft the antenna itself hears
    /// has come onto the map, outside its near distance. At most once in
    /// NEAR_REARM_S for a watch; kept in memory only, never recorded.
    private func onTheMap(_ model: RadarViewModel, now: Int) {
        var on: Set<UUID> = []
        for id in order {
            guard let w = live[id], w.target.kind == .aircraft, w.fromRadar == nil || w.moments.contains(.near), let hex = w.target.hex?.lowercased(),
                  sky.onRadar.contains(hex), let r = sky.byHex[hex], r.labelled, r.antenna, !unseen(w, r),
                  let lat = r.lat, let lon = r.lon, now - r.at <= WatchMatch.matchStaleS else { continue }
            on.insert(id)
            guard !wasOnMap.contains(id), mapSaidAt[id].map({ now - $0 >= WatchMatch.nearRearmS }) ?? true else { continue }
            // inside its distance the moment itself tells
            let here = w.place.kind == .radar ? radarPlace : model.me.map { [$0.lat, $0.lon] }
            if let here, WatchMatch.distanceNm(here, [lat, lon]) <= w.place.nm ?? WatchMatch.nearDefaultNm { continue }
            mapSaidAt[id] = now
            raise(Banner(id: id.uuidString + ":map", watch: id, kind: .onTheMap, hex: hex, name: name(of: w)))
        }
        wasOnMap = on
    }

    // ---- what the map draws, and what the rows say (#161) ------------------------

    /// The marks and each flight's status, from the watches as they are now.
    private func refresh(now: Int) {
        guard let model else { return }
        var marks: [WatchMark] = []
        var said: [UUID: Status] = [:]
        for id in order {
            guard let w = live[id] else { continue }
            if let mark = mark(for: w, now: now) { marks.append(mark) }
            if let s = status(of: w, now: now, model: model) { said[id] = s }
        }
        if model.watchMarks != marks { model.watchMarks = marks }
        if status != said { status = said }
    }

    /// Climbing out, an aircraft's speed says little about the flight: 2,000
    /// nm at 200 kt was shown as 10 hours (2026-12-27). The time to go
    /// that is shown starts at a usual cruise speed and moves over to the
    /// aircraft's own as it leaves its origin behind, all of it by this far
    /// out, or a third of the way on a short route. Only what is shown: the
    /// rules, which the radar shares, keep `WatchMatch.eta`.
    nonisolated static let shownOwnSpeedNm = 150.0
    nonisolated static func shownEta(last: Watch.Heard, origin: [Double]?, destination: [Double]?) -> Int? {
        guard let gs = last.gs, gs >= WatchMatch.estimateMinGsKt, let dest = WatchMatch.place(destination) else { return nil }
        let p = [last.lat, last.lon]
        let own: Double                 // how much its own speed counts, 0 to 1
        if let origin = WatchMatch.place(origin) {
            let flown = WatchMatch.distanceNm(origin, p)
            own = min(1, flown / max(1, min(shownOwnSpeedNm, (flown + WatchMatch.distanceNm(p, dest)) / 3)))
        } else {
            own = (last.vrate ?? 0) >= WatchMatch.matchClimbFpm ? 0 : 1
        }
        return WatchMatch.eta(from: p, gs: max(gs, WatchMatch.matchCruiseKt + (gs - WatchMatch.matchCruiseKt) * own), destination: dest)
    }

    private func mark(for w: Watch, now: Int) -> WatchMark? {
        switch w.target.kind {
        case .flight:
            guard let m = w.matched, let hex = hex(of: w), let last = m.last else { return nil }
            let state = m.state ?? .waiting
            let ended = state == .landed || state == .probablyLanded
            let away = WatchMatch.turnedAway(w)
            var position = [last.lat, last.lon]
            var estimated = false
            var eta: Int?
            if !ended, !last.ground {
                if state == .estimated || state == .lost {
                    estimated = true
                    position = WatchMatch.estimate(last: last, destination: m.destinationPos, turnedAway: away, now: now)
                } else if !inSky.contains(w.id) {
                    // between answers it is carried on, as the map carries
                    // any aircraft of the network's
                    position = WatchMatch.estimate(last: last, destination: m.destinationPos, turnedAway: away, now: now)
                }
                eta = Self.shownEta(last: last, origin: m.originPos, destination: m.destinationPos)
                    .map { max(0, $0 - max(0, now - last.at)) }
            }
            let shown = m.destinationPos != nil && m.routeUnconfirmed != true && !away
                && (state == .airborne || state == .estimated || state == .approach)
            return WatchMark(id: w.id, kind: .flight, hex: hex, name: name(of: w),
                             tag: m.callsign ?? w.target.callsign ?? "", state: state, position: position,
                             track: last.track, estimated: estimated, trail: trail(w.id),
                             destination: m.destinationPos, pathShown: shown,
                             leftNm: ended ? nil : m.destinationPos.map { WatchMatch.distanceNm(position, $0) }, etaS: eta,
                             scheduled: isScheduled(w))
        case .aircraft:
            guard let hex = w.target.hex?.lowercased(), let r = sky.byHex[hex], r.labelled, !unseen(w, r),
                  let lat = r.lat, let lon = r.lon else { return nil }
            return WatchMark(id: w.id, kind: .aircraft, hex: hex, name: name(of: w), tag: r.flight ?? "",
                             state: r.ground ? .waiting : .airborne, position: [lat, lon], track: r.track)
        case .type, .group:
            return nil
        }
    }

    /// Whether the network may be asked on this flight's behalf at all: a
    /// scheduled airline's callsign (the #150 review, F5).
    private func isScheduled(_ w: Watch) -> Bool {
        WatchFlightNumber.isScheduledAirline(callsign: w.target.callsign, airlines: Self.airlines)
    }

    private func status(of w: Watch, now: Int, model: RadarViewModel) -> Status? {
        guard w.target.kind == .flight else { return nil }
        // the relay said to wait, or did not answer
        let trouble: Status? = now < budget.quietUntil ? (budget.quotaWait ? .allowanceUsed : .unreachable)
            : (unreachable ? .unreachable : nil)
        if let hex = hex(of: w) {
            // its row is worded from the watch; only trouble finding it is added
            if isOver(w) || w.matched?.state == .probablyLanded || inSky.contains(w.id) || model.followHex == hex
                || !asks(model) || !isScheduled(w) { return .found }
            return trouble ?? .found
        }
        if let why = doubtWhy[w.id], doubts[w.id] != nil { return .doubtful(why) }
        guard let window = WatchSearch.window(w) else { return .noRoute }
        if now < window.lowerBound { return .beforeWindow(window.lowerBound) }
        if now > window.upperBound { return .notFound }
        if !model.networkOn { return .networkOff }
        if !isScheduled(w) { return .airlineOnly }
        if !Self.asksNetwork || model.isDemo || budget.capReached(now: now) { return .notAsking }
        return trouble ?? .looking
    }

    // ---- asking the network (#164) ----------------------------------------------

    /// Whether the tracker's own questions happen at all just now.
    private func asks(_ model: RadarViewModel) -> Bool {
        Self.asksNetwork && model.networkOn && !model.isDemo && !model.networkPaused
    }

    /// One area, when one is due and the budget allows. Flight watches of
    /// scheduled airlines only; never one the app is already hearing, one
    /// the follow is asking about, or one waiting for the person to pick.
    private func askIfDue(now: Int) {
        guard let model, asking == nil, asks(model) else { return }
        if budget.radar != model.hasRadar { budget.radar = model.hasRadar }
        let about = order.compactMap { live[$0] }.filter { w in
            w.target.kind == .flight && isScheduled(w) && !cancelled(w) && !inSky.contains(w.id) && doubts[w.id] == nil
                && (hex(of: w).map { $0 != model.followHex } ?? true)
        }
        let ask = budget.next(about, now: now) { area in
            model.viewCovers(Coordinate(lat: area.lat, lon: area.lon), reach: WatchBudget.budgetReachNm)
        }
        keepCount()
        guard let ask else { return }
        asking = Task { [weak self] in
            let look = await model.watchLook(around: Coordinate(lat: ask.area.lat, lon: ask.area.lon))
            self?.answered(ask, look)
        }
    }

    /// The day's count of questions, kept as three bare numbers: the day,
    /// the count, and when the last question was.
    private func keepCount() {
        guard keptCount?.day != budget.day || keptCount?.used != budget.used || keptCount?.last != budget.last else { return }
        keptCount = (budget.day, budget.used, budget.last)
        defaults.set(budget.day, forKey: Self.asksDayKey)
        defaults.set(budget.used, forKey: Self.asksUsedKey)
        if let last = budget.last { defaults.set(last, forKey: Self.asksLastKey) }
    }

    /// The answer to one question. Only the watched aircraft are taken from
    /// it: nothing else it holds is kept or shown.
    private func answered(_ ask: WatchBudget.Ask, _ look: NetworkFeed.Look?) {
        asking = nil
        let now = clock()
        // nothing was asked: the network was switched off meanwhile
        guard let look else { return }
        guard let items = look.aircraft else {
            let wait = look.retryAfterS.map { Int($0.rounded(.up)) }
            if look.quota {
                budget.refused(.quota, retryAfterS: wait, now: now)
            } else if look.busy {
                budget.refused(.busy, retryAfterS: wait, now: now)
            } else {
                unreachable = true
            }
            refresh(now: now)
            return
        }
        unreachable = false
        sync()
        var held = Sky()
        for item in items {
            // The network's word: never the antenna's, and with no labels.
            var a = WatchAircraft(record: item.raw, now: now)
            a.hex = a.hex.lowercased()
            a.at = Int(item.reportedAt.timeIntervalSince1970.rounded())
            a.antenna = false
            a.labelled = false
            a.group = nil
            a.isPrivate = nil
            a.category = nil
            if a.reg == nil { a.reg = item.extra.r }
            if let b = held.byHex[a.hex], b.at >= a.at { continue }
            held.byHex[a.hex] = a
        }
        // What the app already knows of an address stands: one it holds as
        // hidden is hidden here too, and the radar's word that it is a
        // private person's is taken, which the network's record never says.
        for (hex, var a) in held.byHex {
            if !WatchRules.isHidden(dbFlags: a.dbFlags), model?.isHidden(hex) == true { a.dbFlags = WatchRules.hiddenMask }
            if let p = model?.planes[hex], p.fromFeed {
                a.group = p.rare?.group
                a.isPrivate = p.rare?.isPrivate
                a.category = p.notable?.category
            }
            held.byHex[hex] = a
        }
        for (hex, a) in held.byHex {
            if let flight = a.flight { held.byCallsign[WatchMatch.normalCallsign(flight), default: []].append(hex) }
        }
        var urgent = false
        var heard: Set<UUID> = []
        for id in order {
            guard let w = live[id], w.target.kind == .flight, isScheduled(w) else { continue }
            // Only the flight that was asked about can be missed by it, and
            // only when the whole area came back. Wherever it should be by
            // now: the area asked was the best place there was to look, and
            // a flight not heard there is silent by the clock. (Held to
            // areas that reach where it should be, a flight last heard long
            // ago was asked about at that old place for ever.)
            let missed: (Watch, [Double]) -> Bool = { watch, _ in
                watch.id == ask.watch && !look.partial
            }
            if frame(w, in: held, now: now, heard: &heard, missed: missed) { urgent = true }
        }
        save(now: now, urgent: urgent)
        refresh(now: now)
    }

    // ---- trails (#171) ----------------------------------------------------------

    private var trailsURL: URL { directory.appendingPathComponent(Self.trailsName, isDirectory: true) }
    private func trailURL(_ id: UUID) -> URL { trailsURL.appendingPathComponent(id.uuidString + ".json") }
    private var stateURL: URL { directory.appendingPathComponent(Self.stateName) }

    /// The trail kept for a flight, read from its file the first time.
    private func trail(_ id: UUID) -> [WatchTrail.Point] {
        if let have = trails[id] { return have }
        let read = (try? Data(contentsOf: trailURL(id))).map(WatchTrail.decode) ?? []
        trails[id] = read
        return read
    }

    private func addToTrail(_ id: UUID, _ heard: Watch.Heard) {
        let have = trail(id)
        // only ever onward: an older answer adds nothing
        if let last = have.last, heard.at <= last.at { return }
        let next = WatchTrail.adding(heard, to: have)
        guard next != have else { return }
        trails[id] = next
        trailDirty.insert(id)
    }

    /// A flight just matched to an aircraft the radar hears begins with
    /// the radar's own trail of it, which the app already has.
    private func seedTrail(_ id: UUID, hex: String) {
        guard trail(id).isEmpty, let p = model?.planes[hex], !p.isNetwork else { return }
        var points: [WatchTrail.Point] = []
        for fix in p.history {
            let ground = fix.altFt <= 0
            points = WatchTrail.adding(Watch.Heard(lat: fix.lat, lon: fix.lon, altFt: ground ? nil : fix.altFt,
                                                   ground: ground, at: Int(fix.at.timeIntervalSince1970.rounded()),
                                                   antenna: true), to: points)
        }
        guard !points.isEmpty else { return }
        trails[id] = points
        trailDirty.insert(id)
    }

    /// Once a minute until the radar has answered: the phone may not be home yet.
    private func askTrailsIfDue(now: Int) {
        guard let askTrails, let model, model.hasRadar, !model.isDemo,
              !(0..<Self.trailsAskEveryS).contains(now - trailsAskedAt) else { return }
        let hexes = Set(order.compactMap { id -> String? in
            guard let w = live[id], w.target.kind == .flight, let hex = hex(of: w), trailsFilled[id] != hex else { return nil }
            return hex
        })
        guard !hexes.isEmpty else { return }
        trailsAskedAt = now
        askTrails(hexes)
    }

    /// What the radar heard, by address and then callsign, of the addresses
    /// it was asked about: each flight takes what fits it.
    func radarTrails(_ heard: [String: [String: [Watch.Heard]]], for asked: Set<String>) {
        let now = clock()
        sync()
        var changed = false
        for id in order {
            guard let w = live[id], w.target.kind == .flight, let hex = hex(of: w), asked.contains(hex),
                  trailsFilled[id] != hex else { continue }
            trailsFilled[id] = hex
            guard let cs = w.matched?.callsign ?? w.target.callsign, let of = heard[hex]?[WatchMatch.normalCallsign(cs)] else { continue }
            let have = trail(id)
            guard let from = [have.first?.at, w.matched?.last?.at, w.matched?.airborneAt, w.matched?.firstMatchedAt]
                .compactMap({ $0 }).min() else { continue }
            let to = w.matched?.landedAt.map { min($0 + WatchTrail.trailGapS, now) } ?? now
            let next = WatchTrail.filling(have, heard: of, from: from, to: to, groundS: Self.trailGroundS, legS: Self.trailLegS)
            guard next != have else { continue }
            trails[id] = next
            trailDirty.insert(id)
            changed = true
        }
        if changed { refresh(now: now) }
    }

    private func writeTrails(now: Int, all: Bool = false) {
        guard !trailDirty.isEmpty, all || now - trailWrittenAt >= Self.trailWriteEveryS else { return }
        trailWrittenAt = now
        try? FileManager.default.createDirectory(at: trailsURL, withIntermediateDirectories: true)
        for id in trailDirty {
            guard let points = trails[id], live[id] != nil else { continue }
            // the watch file's own options: whole or not at all, and
            // readable only after the phone's first unlock
            try? WatchTrail.encode(points).write(to: trailURL(id),
                                                 options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])
        }
        trailDirty = []
    }

    private func deleteTrail(_ id: UUID) {
        try? FileManager.default.removeItem(at: trailURL(id))
    }

    /// Every trail file whose flight is not in the list is removed.
    private func sweepTrails(_ ids: Set<UUID>) {
        guard swept != ids else { return }
        swept = ids
        let files = (try? FileManager.default.contentsOfDirectory(at: trailsURL, includingPropertiesForKeys: nil)) ?? []
        for file in files {
            if let id = UUID(uuidString: file.deletingPathExtension().lastPathComponent), ids.contains(id) { continue }
            try? FileManager.default.removeItem(at: file)
        }
    }

    private func writeKept() {
        if kept == Kept() {
            try? FileManager.default.removeItem(at: stateURL)
            return
        }
        try? FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.sortedKeys]
        guard let data = try? encoder.encode(kept) else { return }
        try? data.write(to: stateURL, options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])
    }

    // ---- the app leaves the front and comes back ---------------------------------

    /// The app is leaving the front: what was not saved yet is saved now.
    func leftFront() {
        let now = clock()
        sync()
        save(now: now, urgent: true)
        writeTrails(now: now, all: true)
        planNotices(now: now)
    }

    /// The app is at the front again.
    func cameToFront() {
        let now = clock()
        sync()
        clearNotices()
        trailsFilled = [:]
        retryRoutes(now: now)
        askFlightStatus()
    }

    // ---- following a watched flight (#170) ----------------------------------------

    /// Which watch is being followed is kept beside the watches, never in
    /// the preferences: a relaunch takes the follow up from the watch's own
    /// last position.
    private func keepFollowed(_ id: UUID?) {
        guard kept.follow != id else { return }
        kept.follow = id
        writeKept()
    }

    private func restoreFollow() {
        guard let model, let id = kept.follow else { return }
        guard model.followHex == nil, let w = live[id], w.target.kind == .flight, isScheduled(w), !isOver(w),
              w.matched?.state != .probablyLanded, let fix = followFix(w) else { return }
        // Only a flight still on its way by the clock: one that has had
        // time to arrive and has not been heard since is not taken up again.
        let places = WatchPlaces(radar: radarPlace, me: model.me.map { [$0.lat, $0.lon] })
        let state = WatchMatch.step(w, aircraft: [], places: places, groups: groups, now: clock()).watch.matched?.state
        guard state == .airborne || state == .approach || state == .estimated
                || (state == .waiting && TimeInterval(clock() - (w.matched?.last?.at ?? 0)) < RadarViewModel.followMaxS)
        else { return }
        _ = model.followWatched(fix)
    }

    // ---- the route of a flight (#162) -------------------------------------------

    /// Whether a callsign's route may be asked for: the switch, the public
    /// network, and a scheduled airline's flight.
    private func routesAsked(for callsign: String) -> Bool {
        guard Self.routeLookupForAbsentFlights, let model, model.networkOn, !model.isDemo else { return false }
        return WatchFlightNumber.isScheduledAirline(callsign: callsign, airlines: Self.airlines)
    }

    /// Ask for a callsign's route: once, when the person has finished
    /// typing, never for each character. That one callsign, with no position.
    func askRoute(callsign: String) {
        let cs = WatchMatch.normalCallsign(callsign)
        guard routesAsked(for: cs), let model else { return }
        // each new question waits its own time for an answer
        if routeAsked[cs] == nil || model.routeClient.cache[cs] == nil { routeAsked[cs] = clock() }
        routeWaiting.insert(cs)
        model.routeClient.queueLookup(callsign: cs, lat: nil, lon: nil)
    }

    /// What is known of a callsign's route. It asks nothing.
    func routeAnswer(callsign: String) -> RouteAnswer {
        let cs = WatchMatch.normalCallsign(callsign)
        guard routesAsked(for: cs), let model else { return .off }
        if let answer = model.routeClient.cache[cs] {
            guard let stops = answer?.stops, stops.count >= 2 else { return .noRoute }
            return .stops(stops)
        }
        guard let at = routeAsked[cs] else { return .off }
        return clock() - at >= Self.routeAnswerWaitS ? .noAnswer : .asking
    }

    /// The add screen hears of an answer, or of none in time, at the next tick.
    private func announceRoutes(now: Int) {
        guard !routeWaiting.isEmpty, let model else { return }
        var told = false
        for cs in routeWaiting {
            let answered = model.routeClient.cache[cs] != nil
            guard answered || now - (routeAsked[cs] ?? now) >= Self.routeAnswerWaitS else { continue }
            routeWaiting.remove(cs)
            told = true
        }
        if told { objectWillChange.send() }
    }

    /// Where a stop is: as the answer said, else from the app's own airports.
    private func position(of stop: FeedRouteStop) -> [Double]? {
        if let lat = stop.lat, let lon = stop.lon { return [lat, lon] }
        return stop.code.flatMap(AirportTable.byCode).map { [$0.coordinate.lat, $0.coordinate.lon] }
    }

    /// The person turned the looked-up route down and saved the flight with
    /// no airports: that answer is not put back, nor asked for again.
    func routeTurnedDown(_ watch: UUID) {
        guard kept.noRoute?.contains(watch.uuidString) != true else { return }
        kept.noRoute = (kept.noRoute ?? []) + [watch.uuidString]
        writeKept()
    }

    private func keepRoute(_ watch: UUID) {
        kept.noRoute?.removeAll { $0 == watch.uuidString }
        if kept.noRoute?.isEmpty == true { kept.noRoute = nil }
    }

    private func routeRefused(_ watch: UUID) -> Bool { kept.noRoute?.contains(watch.uuidString) == true }

    /// A saved flight with no route takes one as soon as an answer has it:
    /// copied into the watch, so the answers being emptied later costs
    /// nothing. Only a route of two stops says which way the flight goes;
    /// with more the person chooses the part. True when a watch changed.
    private func fillRoutes(_ model: RadarViewModel) -> Bool {
        guard Self.routeLookupForAbsentFlights else { return false }
        var changed = false
        for id in order {
            guard var w = live[id], w.target.kind == .flight, hex(of: w) == nil, w.matched?.destinationPos == nil,
                  w.matched?.originPos == nil, !routeRefused(id), let callsign = w.target.callsign
            else { continue }
            let cs = WatchMatch.normalCallsign(callsign)
            guard routesAsked(for: cs), let stops = (model.routeClient.cache[cs] ?? nil)?.stops, stops.count == 2,
                  let from = position(of: stops[0]), let to = position(of: stops[1]) else { continue }
            var m = w.matched ?? Watch.Matched()
            m.origin = stops[0].code
            m.destination = stops[1].code
            m.originPos = from
            m.destinationPos = to
            w.matched = m
            live[id] = w
            dirty.insert(id)
            changed = true
        }
        return changed
    }

    /// A flight that still has no route is asked about again: when the app
    /// opens or comes to the front, and on "Look again". At most once an
    /// hour and six times a day for a flight, however often the app is
    /// opened.
    @discardableResult
    private func retryRoutes(now: Int, only: UUID? = nil) -> Bool {
        guard Self.routeLookupForAbsentFlights, let model else { return false }
        var wrote = false
        for id in order where only == nil || only == id {
            guard let w = live[id], w.target.kind == .flight, hex(of: w) == nil, w.matched?.destinationPos == nil,
                  w.matched?.originPos == nil, !routeRefused(id), let callsign = w.target.callsign
            else { continue }
            let cs = WatchMatch.normalCallsign(callsign)
            guard routesAsked(for: cs), (model.routeClient.cache[cs] ?? nil) == nil else { continue }
            // a time after now (the clock was set back) counts as now
            let times = (kept.routeAsks[id.uuidString] ?? []).map { min($0, now) }.filter { now - $0 < 86_400 }
            guard times.count < Self.routeRetriesADay, times.last.map({ now - $0 >= Self.routeRetryEveryS }) ?? true
            else { continue }
            kept.routeAsks[id.uuidString] = times + [now]
            wrote = true
            model.routeClient.forget(callsign: cs)
            model.routeClient.queueLookup(callsign: cs, lat: nil, lon: nil)
        }
        if wrote { writeKept() }
        return wrote
    }

    // ---- from an aircraft's details (#163, #179) ----------------------------------

    private func hidden(_ plane: PlaneState) -> Bool {
        WatchRules.isHidden(dbFlags: plane.dbFlags) || (model?.isHidden(plane.hex) ?? false)
    }

    /// The flight watch that already has this aircraft, if any.
    private func flightWatch(on plane: PlaneState) -> Watch? {
        let address = plane.hex.lowercased()
        return order.compactMap { live[$0] }.first { $0.target.kind == .flight && hex(of: $0) == address && !isOver($0) }
    }

    /// Whether it is known where the flight goes, as `myFlight` would save it:
    /// without that the radar is asked for no alert (WatchAlertList.why).
    func knowsWhereTo(_ plane: PlaneState) -> Bool {
        guard let stops = model?.routeClient.answer(for: plane)?.stops, let last = leg(of: stops, at: plane)?.1 else { return false }
        return position(of: last) != nil
    }

    /// Whether "Track this flight" is offered: a scheduled airline's
    /// callsign on an aircraft that is not hidden, not in a private
    /// category by the radar's word, and not a watched flight already.
    func canBeMyFlight(_ plane: PlaneState) -> Bool {
        guard WatchFlightNumber.isScheduledAirline(callsign: plane.cs, airlines: Self.airlines), !hidden(plane),
              flightWatch(on: plane) == nil else { return false }
        let target = Watch.Target(kind: .flight, callsign: WatchMatch.normalCallsign(plane.cs))
        return WatchRules.refusal(target: target, dbFlags: plane.dbFlags, rarePrivate: plane.rare?.isPrivate,
                                  category: plane.notable?.category, groups: groups) == nil
    }

    /// Make a flight watch of this aircraft, dated today. Its route is the
    /// aircraft's own, as the app already has it: nothing is asked.
    func myFlight(_ plane: PlaneState) -> WatchList.AddResult {
        guard let list, let model, canBeMyFlight(plane) else { return .failed }
        let now = clock()
        let cs = WatchMatch.normalCallsign(plane.cs)
        let target = Watch.Target(kind: .flight, number: cs, date: Self.day(now), callsign: cs, dateIs: .departure)
        var m = Watch.Matched(hex: plane.hex.lowercased(), reg: plane.reg, callsign: cs, firstMatchedAt: now)
        m.confirmed = true
        m.state = .waiting
        if let route = model.routeClient.answer(for: plane),
           let (first, last) = leg(of: route.stops ?? [], at: plane) {
            m.origin = first.code
            m.destination = last.code
            m.originPos = position(of: first)
            m.destinationPos = position(of: last)
            if route.plausible == false { m.routeUnconfirmed = true }
        }
        let role = Watch.Role.following
        // "open", as a flight added by its number is: watched only while the app is open
        let made = list.add(target: target, role: role, place: Watch.Place(kind: .open),
                            moments: WatchRules.defaultMoments(target: target, role: role),
                            dbFlags: plane.dbFlags, rarePrivate: plane.rare?.isPrivate,
                            category: plane.notable?.category, matched: m, groups: groups, now: now)
        if case .added = made {
            sync()
            refresh(now: now)
        }
        return made
    }

    // ---- the airline's times (docs/flight-lookups.md, design 4.3 to 4.5) -------------

    /// Add a flight found by a search (the confirmation card's three
    /// buttons): the leg with its schedule, the role's moments, place open.
    /// `also` is the next leg of a "Both legs" add, added the same way once
    /// the first is. The result is the first leg's.
    func searched(_ leg: FlightSearch.Leg, answer: FlightSearch.Answer, role: Watch.Role, also: FlightSearch.Leg?,
                  showOnRadar: Bool? = nil) -> WatchList.AddResult {
        let first = add(leg, answer: answer, role: role, showOnRadar: showOnRadar)
        if case .added = first, let also { _ = add(also, answer: answer, role: role, showOnRadar: showOnRadar) }
        return first
    }

    private func add(_ leg: FlightSearch.Leg, answer: FlightSearch.Answer, role: Watch.Role, showOnRadar: Bool?) -> WatchList.AddResult {
        guard let list, let number = Self.tidyNumber(leg.number ?? leg.callsign),
              let leaves = leg.from.sched ?? leg.from.revised else { return .failed }
        let now = clock()
        // the leg's own day where it leaves, as on the ticket
        let date = Self.localDay(leaves, tz: leg.from.tz, offset: leg.from.offset)
        // The number and the day the person chose, and the callsign read
        // from the number as the form reads one. Nothing else of the lookup
        // goes outside the schedule: the airports, the route and the map's
        // path come from the route records or the person, as for a typed
        // flight (AeroDataBox never reaches the map).
        let target = Watch.Target(kind: .flight, number: number, date: date, callsign: Self.callsign(number: number),
                                  dateIs: .departure)
        let made = list.add(target: target, role: role, place: Watch.Place(kind: .open),
                            moments: WatchRules.defaultMoments(target: target, role: role),
                            dbFlags: nil, rarePrivate: nil, category: nil, matched: nil, showOnRadar: showOnRadar,
                            groups: groups, now: now)
        guard case .added(var w) = made else { return made }
        var s = FlightSearch.schedule(from: leg, answer: answer, shown: nil)
        // what the card showed is not told again (4.3)
        s.told = Self.shown(s)
        w.schedule = s
        // the watch stands without its schedule if this save fails: the
        // next lookup gives it one
        _ = put(w)
        sync()
        // its route, from the route records, as for a typed flight
        retryRoutes(now: now)
        refresh(now: now)
        return .added(list.watches.first { $0.id == w.id } ?? w)
    }

    /// What a result card showed of a flight: its delays, its gate and
    /// whether it is cancelled.
    private static func shown(_ s: Watch.Schedule) -> Watch.Schedule.Told {
        var t = Watch.Schedule.Told()
        t.delayMin = max(0, FlightSearch.Words.depDelayMin(s) ?? 0)
        t.arrDelayMin = max(0, FlightSearch.Words.arrDelayMin(s) ?? 0)
        if let gate = s.from.gate, !gate.isEmpty { t.gate = gate }
        if s.status == "cancelled" { t.cancelled = true }
        return t
    }

    /// A flight number as a watch keeps it: upper case, no spaces or dashes.
    private static func tidyNumber(_ number: String?) -> String? {
        guard let number else { return nil }
        let tidy = WatchMatch.unspaced(number, also: "-").uppercased()
        return tidy.isEmpty ? nil : tidy
    }

    /// The callsign of a flight number, read as the form reads one: never
    /// from the lookup's answer.
    private static func callsign(number: String) -> String? {
        switch WatchFlightNumber.parse(number, iataToIcao: iataToIcao) {
        case .callsign(let cs): return cs
        case .airline(_, _, let callsigns) where callsigns.count == 1: return callsigns[0]
        default: return nil
        }
    }

    /// The day ("YYYY-MM-DD") a time falls on at an airport: in its zone,
    /// else at its offset, else in UTC.
    nonisolated static func localDay(_ t: Int, tz: String?, offset: Int?) -> String {
        let f = DateFormatter()
        f.calendar = Calendar(identifier: .gregorian)
        f.locale = Locale(identifier: "en_US_POSIX")
        f.timeZone = tz.flatMap(TimeZone.init(identifier:)) ?? offset.flatMap { TimeZone(secondsFromGMT: $0 * 60) }
            ?? TimeZone(identifier: "UTC")
        f.dateFormat = "yyyy-MM-dd"
        return f.string(from: Date(timeIntervalSince1970: TimeInterval(t)))
    }

    /// This phone may no longer look up flights: every watch's schedule and
    /// lookup go, in one write, and the remembered status is forgotten. The
    /// number, day and callsign the person chose stay; nothing else of the
    /// lookup was ever kept outside the schedule.
    func dropSchedules() {
        let now = clock()
        sync()
        var any = false
        for id in order {
            guard var w = live[id], w.schedule != nil || w.lookup != nil else { continue }
            w.schedule = nil
            w.lookup = nil
            live[id] = w
            dirty.insert(id)
            any = true
        }
        if !callsignNews.isEmpty { callsignNews = [:] }
        if !news.isEmpty { news = [] }
        if kept.scheduleAsks != nil || kept.scheduleHold != nil {
            kept.scheduleAsks = nil
            kept.scheduleHold = nil
            writeKept()
        }
        model?.flightClient.forget()
        if any {
            save(now: now, urgent: true)
            refresh(now: now)
        }
    }

    /// The flight page's "Check again": its times are asked for now, unless
    /// the relay said to wait, the flight was asked about in the last five
    /// minutes, or the day's ceiling for the flight is used. Every ask is a
    /// new call: the relay keeps no copy.
    func checkAgain(_ watch: UUID) {
        let now = clock()
        sync()
        guard flightTimesOn, lookingUp == nil, now >= scheduleQuietUntil, let w = live[watch], w.target.kind == .flight,
              !isOver(w), asksToday(w.id, now: now).count < FlightSearch.refreshesADay,
              asksToday(w.id, now: now).last.map({ now - $0 >= Self.scheduleAskGapS }) ?? true else { return }
        lookUp(w, now: now)
    }

    /// The flight's page has said its new callsign.
    func sawCallsignNews(_ watch: UUID) {
        if callsignNews[watch] != nil { callsignNews[watch] = nil }
    }

    /// Whether a flight's times are looked up at all just now: the switch,
    /// and the client (the Settings switch, a radar, no demo, and the
    /// relay's word that this phone may).
    private var flightTimesOn: Bool {
        Self.scheduleLookups && (model?.flightClient.available ?? false)
    }

    /// The client is told whether a radar is set up.
    private func syncFlightRadar(_ model: RadarViewModel) {
        if model.flightClient.hasRadar != model.hasRadar { model.flightClient.hasRadar = model.hasRadar }
    }

    /// The relay is asked whether this phone may look up flights: when the
    /// app opens and comes to the front (the client asks at most every ten
    /// minutes).
    private func askFlightStatus() {
        guard Self.scheduleLookups, let model else { return }
        syncFlightRadar(model)
        let client = model.flightClient
        Task { await client.refreshStatus() }
    }

    private func cancelled(_ w: Watch) -> Bool { w.schedule?.status == "cancelled" }

    /// Whether the watch's ADS-B state is in the air or later.
    private func airborne(_ w: Watch) -> Bool {
        guard let m = w.matched else { return false }
        if m.airborneAt != nil { return true }
        switch m.state ?? .waiting {
        case .waiting: return false
        case .airborne, .estimated, .approach, .landed, .probablyLanded, .lost: return true
        }
    }

    /// What the phone may no longer keep (4.4) goes: every schedule, and
    /// every lookup's result, six days after the relay's fetch, whatever
    /// the role. True when a watch changed.
    private func dropOldSchedules(now: Int) -> Bool {
        var changed = false
        for id in order {
            guard var w = live[id] else { continue }
            var touched = false
            if w.schedule != nil, !FlightSearch.keepSchedule(w, now: now) { w.schedule = nil; touched = true }
            if w.lookup != nil, !FlightSearch.keepLookup(w, now: now) { w.lookup = nil; touched = true }
            guard touched else { continue }
            if w.schedule == nil { callsignNews[id] = nil }
            live[id] = w
            dirty.insert(id)
            changed = true
        }
        let old = news.filter { n in n.schedule.map { now > $0.fetchedAt + FlightSearch.keepS } ?? false }
        if !old.isEmpty { news.removeAll { old.contains($0) } }
        return changed
    }

    /// The times a flight's schedule was asked for in the last day.
    private func asksToday(_ id: UUID, now: Int) -> [Int] {
        // a time after now (the clock was set back) counts as now
        (kept.scheduleAsks?[id.uuidString] ?? []).map { min($0, now) }.filter { now - $0 < 86_400 }
    }

    private func forgetScheduleAsks(_ id: UUID) {
        kept.scheduleAsks?[id.uuidString] = nil
        if kept.scheduleAsks?.isEmpty == true { kept.scheduleAsks = nil }
        kept.scheduleHold?[id.uuidString] = nil
        if kept.scheduleHold?.isEmpty == true { kept.scheduleHold = nil }
    }

    /// What a flight's lookup asks: its number (else its callsign) on its date.
    private static func question(_ w: Watch) -> (number: String, date: String, by: String)? {
        guard w.target.kind == .flight, let date = w.target.date, !date.isEmpty else { return nil }
        if let number = tidyNumber(w.target.number) { return (number, date, "number") }
        if let cs = w.target.callsign.map(WatchMatch.normalCallsign), !cs.isEmpty { return (cs, date, "callsign") }
        return nil
    }

    /// At most one flight's times each tick: of those due, the one asked
    /// about longest ago. Never more than `refreshesADay` for a flight in a
    /// day, nor more often than `scheduleAskGapS`.
    private func lookUpIfDue(now: Int) {
        // an earlier version of the app may have left some
        if !Self.scheduleLookups, order.contains(where: { live[$0]?.schedule != nil || live[$0]?.lookup != nil }) { dropSchedules() }
        guard Self.scheduleLookups, let model, lookingUp == nil else { return }
        // the relay said this phone may not: what it had goes
        if case .notEnabled = model.flightClient.status,
           order.contains(where: { live[$0]?.schedule != nil || live[$0]?.lookup != nil }) {
            dropSchedules()
            return
        }
        guard flightTimesOn, now >= scheduleQuietUntil else { return }
        var daysAhead = 180
        if case .enabled(_, _, let days) = model.flightClient.status { daysAhead = days }
        var best: (w: Watch, last: Int)?
        for id in order {
            // one added at the radar has only what the radar gave
            guard let w = live[id], w.target.kind == .flight, w.fromRadar == nil, !isOver(w), Self.question(w) != nil else { continue }
            let asked = asksToday(id, now: now)
            if asked.count >= FlightSearch.refreshesADay { continue }
            if let last = asked.last, now - last < Self.scheduleAskGapS { continue }
            if let until = kept.scheduleHold?[id.uuidString], now < until { continue }
            guard FlightSearch.refreshDue(w, now: now, daysAhead: daysAhead) else { continue }
            let last = asked.last ?? 0
            if best.map({ last < $0.last }) ?? true { best = (w, last) }
        }
        if let best { lookUp(best.w, now: now) }
    }

    /// Ask the relay for one flight's times, through the view model.
    private func lookUp(_ w: Watch, now: Int) {
        guard let model, let q = Self.question(w) else { return }
        let key = w.id.uuidString
        let times = asksToday(w.id, now: now) + [now]
        kept.scheduleAsks = kept.scheduleAsks ?? [:]
        kept.scheduleAsks?[key] = times
        writeKept()
        let id = w.id
        let client = model.flightClient
        lookingUp = Task { [weak self] in
            let outcome = await client.find(number: q.number, date: q.date, by: q.by, forWatch: true)
            self?.lookedUp(id, asked: q, outcome)
        }
    }

    /// The relay's answer for one flight.
    private func lookedUp(_ id: UUID, asked q: (number: String, date: String, by: String), _ outcome: FlightLookupClient.Outcome) {
        lookingUp = nil
        let now = clock()
        sync()
        // gone, or edited into another flight meanwhile: the answer is not its
        guard var w = live[id], let still = Self.question(w), still == q else { return }
        let was = w
        var told: [FlightSearch.Change] = []
        switch outcome {
        case .answer(let a):
            told = take(a, into: &w, now: now)
        case .refused(let reason, _, let retryAfter, _, _):
            switch reason {
            case "out_of_range":
                w.lookup = Watch.Lookup(at: now, result: "far")
            case "bad_request", "not_available":
                w.lookup = Watch.Lookup(at: now, result: "empty")
                kept.scheduleHold = kept.scheduleHold ?? [:]
                kept.scheduleHold?[id.uuidString] = now + Self.scheduleRefusedHoldS
                writeKept()
            case "not_enabled":
                dropSchedules()
                return
            default:
                // quota, near_only, busy, phone_day, too_long,
                // unconfigured: every flight waits
                scheduleQuietUntil = now + max(Self.scheduleWaitMinS, retryAfter ?? 0)
            }
        case .notEnabled:
            dropSchedules()
            return
        case .noAnswer:
            scheduleQuietUntil = now + Self.scheduleWaitMinS
        }
        guard w != was else { return }
        live[id] = w
        dirty.insert(id)
        save(now: now, urgent: true)
        for change in told { tell(change, of: w) }
        refresh(now: now)
    }

    /// An answer put into the watch: its leg's schedule, what changed since
    /// (returned, to be told), the callsign the airline uses, and the
    /// airports when the watch had none.
    private func take(_ a: FlightSearch.Answer, into w: inout Watch, now: Int) -> [FlightSearch.Change] {
        let old = w.schedule
        // an older copy than the one kept changes nothing
        if let old, a.fetched < old.fetchedAt { return [] }
        guard let leg = pick(a.legs ?? [], for: w) else {
            if var s = old {
                // the flight may have been dropped or renumbered
                if s.notFoundAt == nil { s.notFoundAt = now }
                w.schedule = s
                // The old copy's time says it is due, and every ask is a new
                // call: it waits as an empty answer would.
                let day = w.target.date.flatMap(WatchRules.dayStart)
                let wait = FlightSearch.freshFor(dep: day, arr: nil, status: "unknown", empty: true, now: now) ?? 6 * 3600
                kept.scheduleHold = kept.scheduleHold ?? [:]
                kept.scheduleHold?[w.id.uuidString] = now + wait
                writeKept()
            } else {
                w.lookup = Watch.Lookup(at: now, result: "empty")
            }
            return []
        }
        var new = FlightSearch.schedule(from: leg, answer: a, shown: old?.told)
        new.notFoundAt = nil
        let changes = FlightSearch.changes(old: old, new: new, role: w.role, alerts: w.scheduleAlerts, airborne: airborne(w))
        new = FlightSearch.told(new, after: changes)
        w.schedule = new
        w.lookup = nil
        // Another callsign is said on the flight's page only: the watch's
        // own callsign stays the person's, since the map's tag reads it.
        if let cs = new.callsign.map(WatchMatch.normalCallsign), !cs.isEmpty,
           cs != w.target.callsign.map(WatchMatch.normalCallsign), cs != old?.callsign.map(WatchMatch.normalCallsign) {
            callsignNews[w.id] = cs
        }
        return changes
    }

    /// The leg that is the watch's flight: the one between its airports;
    /// failing that, the first on its day.
    private func pick(_ legs: [FlightSearch.Leg], for w: Watch) -> FlightSearch.Leg? {
        func at(_ end: FlightSearch.Leg.End, _ code: String?) -> Bool {
            guard let code = code?.uppercased(), !code.isEmpty else { return true }
            return end.iata?.uppercased() == code || end.icao?.uppercased() == code
        }
        let o = w.matched?.origin, d = w.matched?.destination
        if o != nil || d != nil, let leg = legs.first(where: { at($0.from, o) && at($0.to, d) }) { return leg }
        guard let date = w.target.date else { return nil }
        return legs.first { leg in
            let end = w.target.dateIs == .arrival ? leg.to : leg.from
            guard let t = end.sched ?? end.revised else { return false }
            return Self.localDay(t, tz: end.tz, offset: end.offset) == date
        }
    }

    /// The airline's news, for the list and the flight's page: never a
    /// banner over the map.
    private func tell(_ change: FlightSearch.Change, of w: Watch) {
        let what: String
        switch change {
        case .delayed(let min): what = "delayed:\(min)"
        case .landsLate(let min): what = "lands:\(min)"
        case .gateChange(_, let to): what = "gate:\(to)"
        case .cancelled: what = "cancelled"
        }
        let n = News(id: w.id.uuidString + ":schedule:" + what, watch: w.id, change: change, name: name(of: w), schedule: w.schedule)
        guard !news.contains(where: { $0.id == n.id }) else { return }
        news.append(n)
        if news.count > 20 { news.removeFirst(news.count - 20) }
    }

    /// The part of a route an aircraft is flying: of two stops, those; of
    /// more, the two whose line it is nearest. Two as near (out and
    /// back) are told apart by its track. None when that cannot be told.
    private func leg(of stops: [FeedRouteStop], at plane: PlaneState) -> (FeedRouteStop, FeedRouteStop)? {
        guard stops.count >= 2 else { return nil }
        if stops.count == 2 { return (stops[0], stops[1]) }
        guard let lat = plane.lat, let lon = plane.lon else { return nil }
        var legs: [(nm: Double, ahead: Bool, from: FeedRouteStop, to: FeedRouteStop)] = []
        for i in 0..<(stops.count - 1) {
            guard let a = position(of: stops[i]), let b = position(of: stops[i + 1]) else { continue }
            let ahead = plane.realHdg.map { WatchMatch.off($0, WatchMatch.bearingDeg([lat, lon], b)) <= 60 } ?? false
            legs.append((WatchMatch.segmentDistanceNm(from: [lat, lon], a, b), ahead, stops[i], stops[i + 1]))
        }
        guard let nearest = legs.map(\.nm).min() else { return nil }
        // as near as each other: the one it is flying along
        var on = legs.filter { $0.nm - nearest < 5 }
        if on.count > 1 { on = on.filter(\.ahead) }
        return on.count == 1 ? (on[0].from, on[0].to) : nil
    }

    /// The phone's own day, as a watch's date is written.
    private static func day(_ t: Int) -> String {
        let f = DateFormatter()
        f.calendar = Calendar(identifier: .gregorian)
        f.locale = Locale(identifier: "en_US_POSIX")
        f.timeZone = .current
        f.dateFormat = "yyyy-MM-dd"
        return f.string(from: Date(timeIntervalSince1970: TimeInterval(t)))
    }

    func tailOffer(_ plane: PlaneState) -> TailOffer {
        guard Self.tailWatches, !hidden(plane) else { return .none }
        let address = plane.hex.lowercased()
        let tail = plane.reg.map(Self.tailKey) ?? ""
        if let w = order.compactMap({ live[$0] }).first(where: {
            $0.target.kind == .aircraft && ($0.target.hex?.lowercased() == address
                || ((($0.target.hex ?? "").isEmpty) && !tail.isEmpty && $0.target.reg.map(Self.tailKey) == tail))
        }), w.fromRadar == nil || w.moments.contains(.near) {
            return .stop(w.id)
        }
        // only the radar's own record says whether it is somebody's private aircraft
        guard plane.fromFeed else { return .notIdentified }
        let target = Watch.Target(kind: .aircraft, hex: address, reg: plane.reg)
        return WatchRules.refusal(target: target, dbFlags: plane.dbFlags, rarePrivate: plane.rare?.isPrivate,
                                  category: plane.notable?.category, groups: groups) == nil ? .watch : .refused
    }

    /// Make an aircraft watch of this aircraft: near the radar.
    func keepAnEye(on plane: PlaneState) -> WatchList.AddResult {
        guard let list, tailOffer(plane) == .watch else { return .failed }
        let now = clock()
        let tail = plane.reg.map(Self.tailKey) ?? ""
        if let w = list.watches.first(where: { w in
            w.fromRadar != nil && w.target.kind == .aircraft && (w.target.hex?.lowercased() == plane.hex.lowercased()
                || ((w.target.hex ?? "").isEmpty && !tail.isEmpty && w.target.reg.map(Self.tailKey) == tail))
        }) {
            return tellNear(w)
        }
        let target = Watch.Target(kind: .aircraft, hex: plane.hex.lowercased(), reg: plane.reg)
        var matched: Watch.Matched?
        // Inside the distance already: nothing is said until it has been
        // away and comes back.
        if let radar = radarPlace, let lat = plane.lat, let lon = plane.lon,
           WatchMatch.distanceNm(radar, [lat, lon]) <= WatchMatch.nearDefaultNm {
            var m = Watch.Matched()
            m.nearAt = now
            m.visit = 0
            matched = m
        }
        let made = list.add(target: target, place: Watch.Place(kind: .radar),
                            moments: WatchRules.defaultMoments(target: target, role: nil),
                            dbFlags: plane.dbFlags, rarePrivate: plane.rare?.isPrivate,
                            category: plane.notable?.category, matched: matched, groups: groups, now: now)
        if case .added(let w) = made {
            sync()
            // it is on the map now: that is not news
            wasOnMap.insert(w.id)
            refresh(now: now)
        }
        return made
    }

    /// One saved at the radar's screen: this phone is told of it too.
    private func tellNear(_ w: Watch) -> WatchList.AddResult {
        var w = current(w.id) ?? w
        w.moments = [.near]
        w.alertsClosed = nil
        // inside the distance already: no news until it has been away
        if let radar = radarPlace, let hex = w.target.hex?.lowercased(), let p = model?.planes[hex], let lat = p.lat, let lon = p.lon,
           WatchMatch.distanceNm(radar, [lat, lon]) <= w.place.nm ?? WatchMatch.nearDefaultNm {
            var m = w.matched ?? Watch.Matched()
            m.nearAt = clock()
            m.visit = m.visit ?? 0
            w.matched = m
        }
        guard put(w) else { return .failed }
        wasOnMap.insert(w.id)
        return .added(w)
    }

    /// "Stop alerts for this aircraft": the person's own watch goes; one saved
    /// at the radar's screen stays on it and in the list, and asks nothing
    /// more. False when it was not saved.
    func stopAlerts(_ id: UUID) -> Bool {
        guard let list, let w = list.watches.first(where: { $0.id == id }) else { return true }
        guard w.fromRadar != nil else {
            list.remove(id)
            return !list.watches.contains { $0.id == id }
        }
        var new = current(id) ?? w
        new.moments = []
        return put(new)
    }

    /// Make an aircraft watch from a search that did not see it (#219): by
    /// its tail number, or by its address. Near the radar, as "Alert me
    /// when it's near" makes; with no radar, near the person. Nothing known of its
    /// flags or its category is used, even what the phone has, so the answer
    /// is the same for every aircraft and never tells that one is hidden.
    /// The watch is marked `fromSearch`: one whose aircraft turns out hidden
    /// or private is then never seen (`unseen`), never removed with a note.
    /// One already in the list is that watch.
    func keepAnEye(reg: String?, hex: String?) -> WatchList.AddResult {
        guard Self.tailWatches, let list else { return .failed }
        let tail = reg.map(Self.tailKey).flatMap { $0.isEmpty ? nil : $0 }
        let address = hex.map { $0.lowercased() }.flatMap { $0.isEmpty ? nil : $0 }
        guard tail != nil || address != nil else { return .failed }
        if let w = list.watches.first(where: { w in
            w.target.kind == .aircraft && ((address != nil && w.target.hex?.lowercased() == address)
                || (tail != nil && w.target.reg.map(Self.tailKey) == tail))
        }) {
            return w.fromRadar != nil && !w.moments.contains(.near) ? tellNear(w) : .added(w)
        }
        let target = Watch.Target(kind: .aircraft, hex: address, reg: tail)
        let made = list.add(target: target, place: Watch.Place(kind: radarPlace != nil ? .radar : .me),
                            moments: WatchRules.defaultMoments(target: target, role: nil),
                            dbFlags: nil, rarePrivate: nil, category: nil, fromSearch: true, groups: groups, now: clock())
        if case .added = made {
            sync()
            refresh(now: clock())
        }
        return made
    }

    // ---- the timed landing notice (off) -------------------------

    /// The notices asked for, by their identifiers.
    private var notices: Set<String> = []

    /// A notice's own identifier, never a moment's once-only key: an alert
    /// from the radar carries that, and the two must not replace each other.
    nonisolated static func noticeID(_ watch: UUID) -> String { "landing-due-" + watch.uuidString }

    /// One notification at the time a flight in the air should land, for
    /// when the app is not on screen to say so. It names no flight (the
    /// #150 review, F17), is never recorded as a moment, and is taken away
    /// when the app comes back.
    private func planNotices(now: Int) {
        guard Self.timedLandingNotice else { return }
        var due: [(id: String, watch: UUID, after: Int)] = []
        for id in order {
            guard let w = live[id], w.target.kind == .flight, w.moments.contains(.landed), let m = w.matched,
                  let last = m.last, !last.ground,
                  m.state == .airborne || m.state == .approach || m.state == .estimated,
                  let eta = WatchMatch.eta(from: [last.lat, last.lon], gs: last.gs, destination: m.destinationPos),
                  last.at + eta > now else { continue }
            due.append((Self.noticeID(id), id, last.at + eta - now))
        }
        guard !due.isEmpty else { return }
        for d in due { notices.insert(d.id) }
        UNUserNotificationCenter.current().requestAuthorization(options: [.alert]) { granted, _ in
            guard granted else { return }
            let center = UNUserNotificationCenter.current()
            for d in due {
                let content = UNMutableNotificationContent()
                content.title = "Your flight should be landing about now"
                content.body = "Estimated from when StratoScan was last open. Open it to check."
                content.userInfo = ["watch": d.watch.uuidString]
                let trigger = UNTimeIntervalNotificationTrigger(timeInterval: TimeInterval(max(1, d.after)), repeats: false)
                center.add(UNNotificationRequest(identifier: d.id, content: content, trigger: trigger))
            }
        }
    }

    private func clearNotices(_ only: [String]? = nil) {
        guard Self.timedLandingNotice else { return }
        let ids = only ?? Array(notices)
        guard !ids.isEmpty else { return }
        notices.subtract(ids)
        let center = UNUserNotificationCenter.current()
        center.removePendingNotificationRequests(withIdentifiers: ids)
        center.removeDeliveredNotifications(withIdentifiers: ids)
    }

    /// A flight was deleted, or its aircraft dropped: its notice goes,
    /// waiting or shown.
    private func dropNotice(of w: Watch) {
        guard Self.timedLandingNotice, w.target.kind == .flight else { return }
        clearNotices([Self.noticeID(w.id)])
    }
}
