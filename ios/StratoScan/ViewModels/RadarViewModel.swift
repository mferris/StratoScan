import Foundation
import SwiftUI

@MainActor
final class RadarViewModel: ObservableObject {
    // Overrides the receiver's actual configured position for DISPLAY
    // purposes only (readsb keeps using its own real antenna position
    // internally for signal-range/MLAT math — this only changes what
    // StratoScan centers on). nil auto-detects the receiver's real position
    // from receiver.json instead. Kept in sync with HOME_OVERRIDE in the
    // web version's index.html.
    static let homeOverride: Coordinate? = nil

    // The same outer ring as the kiosk (index.html RANGE_NM), so the phone
    // and the radar count the same aircraft -- whatever the view is zoomed to.
    let ringNm: Double = 20
    /// How far the view reaches from its center: pinch from about a mile, to
    /// see which street an aircraft is over, out to a continent (roadmap 2.9,
    /// 2.23). Past the radar's ring the aircraft come from the public network.
    @Published var rangeNm: Double = 20 { didSet { touched() } }
    static let minRangeNm = 1.0
    static let maxRangeNm = 2000.0
    /// An aircraft to keep in the middle of the view, chosen from its details.
    @Published var followHex: String? { didSet { touched(); if followHex != nil { centreOnMe = false } } }
    /// Center the view on this phone instead of the radar (roadmap 2.7).
    @Published var centreOnMe = false { didSet { touched(); if centreOnMe { followHex = nil } } }
    /// Where this phone is, when the owner has asked to be shown. Stays on the phone.
    @Published var me: Coordinate?
    /// Where the owner has dragged or pinched the view to; nil means the
    /// radar (or the phone, when there is no radar). Anywhere in the world
    /// (roadmap 2.23): the view is a map, the radar's own aircraft cover its
    /// ring and the public network covers the rest.
    @Published var panCentre: Coordinate? { didSet { touched() } }
    /// A radar is paired or configured. Without one the view is the sky
    /// around the phone from the public network (roadmap 2.13).
    @Published var hasRadar = true
    /// Off the view's resting place. Without a radar that place is the
    /// phone, so being centered on it is not "zoomed" (#121): RESET VIEW came
    /// up for the welcome's "live aircraft around you" alone.
    var isZoomed: Bool { abs(rangeNm - ringNm) > 0.01 || panCentre != nil || followHex != nil || (centreOnMe && !restsOnPhone) }
    /// With no radar and no demo the view's resting place is the phone; the
    /// demo rests on its recording's place, as a radar does on its own.
    var restsOnPhone: Bool { !hasRadar && !isDemo }
    /// Following an aircraft or the phone: the center is theirs, not the owner's.
    var centreIsLocked: Bool { followHex != nil || (centreOnMe && me != nil) }

    func setRange(_ nm: Double) { rangeNm = min(Self.maxRangeNm, max(Self.minRangeNm, nm)) }
    func resetView() { rangeNm = ringNm; panCentre = nil; followHex = nil; centreOnMe = false }
    /// The location arrow (#121). Without a radar: back to the phone at the
    /// usual range, every time (it only moved the middle, which hardly
    /// showed zoomed out, and a second tap did nothing at all). With one:
    /// the toggle between the phone and the radar, and on the phone, a view
    /// wider than the ring comes back to it, as Maps does.
    func tapLocationArrow() {
        followHex = nil
        if restsOnPhone {
            panCentre = nil
            rangeNm = ringNm
            centreOnMe = true
            return
        }
        centreOnMe.toggle()
        if centreOnMe {
            if rangeNm > ringNm { rangeNm = ringNm }
        } else {
            panCentre = nil
        }
    }
    /// The arrow is filled while the view is on the phone.
    var onPhone: Bool { restsOnPhone ? (!isZoomed || centreOnMe && panCentre == nil && followHex == nil) : centreOnMe }

    /// Zoom to `nm`, keeping the spot at `anchor` where it is on screen, the
    /// way Maps does. `anchor` is measured from the middle of the view in
    /// radii (x right, y down); `from` is the range and center when the pinch
    /// began. Around the middle when the view is following something.
    func zoom(to nm: Double, anchor: CGPoint, from: (range: Double, centre: Coordinate)) {
        let newRange = min(Self.maxRangeNm, max(Self.minRangeNm, nm))
        guard !centreIsLocked, hasViewCentre else { rangeNm = newRange; return }
        let spot = Geo.moved(from.centre, east: Double(anchor.x) * from.range, north: -Double(anchor.y) * from.range)
        rangeNm = newRange
        panCentre = Geo.moved(spot, east: -Double(anchor.x) * newRange, north: Double(anchor.y) * newRange)
    }

    /// Move the view's center: a drag lets go of anything it was following.
    func pan(to c: Coordinate) {
        // Nowhere to move from yet (no radar, no location): a drag started
        // at 0°N 0°E and left the view in the sea off Africa, the
        // "location is off" card and its demo button gone (#119).
        guard hasViewCentre else { return }
        followHex = nil
        centreOnMe = false
        panCentre = c
    }

    /// The view's center on the ground: the followed aircraft, the phone, the
    /// spot the owner moved to, or the radar.
    var viewCentre: Coordinate {
        if let h = followHex, let p = planes[h] ?? viewNetwork[h], let c = p.displayCoordinate { return c }
        if centreOnMe, let m = me { return m }
        return panCentre ?? radarPlace ?? me ?? Coordinate(lat: 0, lon: 0)
    }
    /// The radar's place, while there is a radar (or the demo's recording).
    /// A radar unpaired a moment ago leaves its place behind: without this
    /// the view stayed there and called it "around you" (review, 2026-11-15).
    private var radarPlace: Coordinate? { (hasRadar || isDemo) ? home : nil }

    /// The view has somewhere to be. Without a radar it has none until the
    /// phone's location arrives or the owner moves the map: until then its
    /// center was 0°N 0°E, in the sea off Africa, and the public network was
    /// asked for the aircraft there (2026-11-15).
    var hasViewCentre: Bool { panCentre != nil || radarPlace != nil || me != nil }

    /// Where a plane is relative to the middle of the view, in nm east and
    /// north on the view's own flat map (Geo.localOffset).
    func offset(_ p: PlaneState) -> (east: Double, north: Double)? {
        guard let c = p.displayCoordinate else { return nil }
        return Geo.localOffset(of: c, from: viewCentre)
    }
    /// How far a plane is from the middle of the view, in nm.
    func distanceFromCentre(_ p: PlaneState) -> Double {
        guard let o = offset(p) else { return .infinity }
        return hypot(o.east, o.north)
    }
    /// This phone and the radar, relative to the middle of the view.
    var meOffset: (east: Double, north: Double)? { me.map { Geo.localOffset(of: $0, from: viewCentre) } }
    var radarOffset: (east: Double, north: Double)? { home.map { Geo.localOffset(of: $0, from: viewCentre) } }
    /// Where the phone is from the radar (bearing and nm), when both are known.
    var meFromRadar: Geo.BearingRange? {
        guard let me, let home else { return nil }
        return Geo.haversineBearingRange(lat1: home.lat, lon1: home.lon, lat2: me.lat, lon2: me.lon)
    }
    /// Where the middle of the view is from the radar.
    var viewFromRadar: Geo.BearingRange? {
        guard let home else { return nil }
        return Geo.haversineBearingRange(lat1: home.lat, lon1: home.lon, lat2: viewCentre.lat, lon2: viewCentre.lon)
    }
    /// The view looks past the radar's own picture: its middle is well out of
    /// the ring, or it is zoomed out past it. There the public network fills
    /// in (roadmap 2.23).
    var beyondRadar: Bool {
        guard hasRadar, home != nil else { return true }
        return (viewFromRadar?.range ?? 0) > ringNm * 0.5 || rangeNm > ringNm * 1.5
    }
    /// The phone is beyond the radar's ring (or there is no radar).
    var awayFromRadar: Bool {
        guard hasRadar else { return true }
        guard let d = meFromRadar?.range else { return false }
        return d > ringNm
    }
    /// The public network's aircraft are wanted: the one switch (roadmap 2.21).
    @Published var networkOn: Bool = AircraftFeedClient.showNetwork {
        didSet {
            AircraftFeedClient.showNetwork = networkOn
            if !networkOn { clearViewNetwork(); awayCentred = false; networkFailures = 0; networkFailing = false; networkBusy = false }
        }
    }
    /// What is under the view: the radar's own aircraft, the public
    /// network's, or the demo recording. For the screen's status line.
    enum Source { case radar, network, demo, none }
    var source: Source {
        if isDemo { return .demo }
        if hasRadar && !beyondRadar && connected { return .radar }
        return networkOn ? .network : (hasRadar && connected ? .radar : .none)
    }
    /// Away from the radar with the network on, the view moved itself onto
    /// the phone (roadmap 2.21). Remembered so the owner can look back at the
    /// radar from away without the app pulling the view home again; cleared
    /// when the phone is back within the ring.
    @Published private(set) var awayCentred = false
    /// The app would like to know where the phone is: with the network on,
    /// it is what tells "away" from "home" and centers the view on you. Not
    /// while the first fetch is still being waited for, so a launch at home
    /// never asks for location.
    var wantsLocation: Bool {
        networkOn && !isDemo && (!hasRadar || viaAway || (!connecting && !connected) || centreOnMe)
    }

    let fetchInterval: TimeInterval = 1.0
    /// Away from home the app reads the radar's public page, through its
    /// tunnel: every 4 s is plenty for a map whose blips move on their own
    /// between reads (RadarView.drMaxS), and asks the radar a quarter as often
    /// (#67; it was every second).
    let awayFetchInterval: TimeInterval = 4.0
    private var currentFetchInterval: TimeInterval {
        (!DemoFeed.isOn && Endpoint.shared.whereNow == .away) ? awayFetchInterval : fetchInterval
    }
    let staleInterval: TimeInterval = 15
    let dropInterval: TimeInterval = 45
    /// The network's aircraft around the view are asked of the relay this
    /// often while the view rests there. Every radar and phone shares one
    /// monthly allowance of them (2026-12-11, #127), and the blips move on
    /// their own in between (PlaneState.carryS).
    static let networkInterval: TimeInterval = 15
    /// A screen nobody has touched for this long (a wall, a desk) asks half as often.
    static let idleAfter: TimeInterval = 300
    static let networkIdleInterval: TimeInterval = 30
    /// A view wider than one disc is up to nine questions and several
    /// megabytes: asked less often.
    static let networkTiledInterval: TimeInterval = 60
    /// The owner's own radar, which shares the copy it has (#88), and the
    /// next try after no answer: these cost the allowance nothing.
    static let networkSoonInterval: TimeInterval = 5
    /// With no answer, the network's aircraft stay on screen this long, as
    /// old as the relay ever serves them.
    static let networkDropInterval: TimeInterval = 120

    @Published private(set) var home: Coordinate?
    @Published private(set) var connected: Bool = false
    /// Opening, or back from the background, and the radar hasn't answered
    /// yet. Said as "connecting", not "no signal": the app opened with NO
    /// SIGNAL for a few seconds every time, before its first fetch.
    @Published private(set) var connecting = true
    private var connectingSince = Date()
    /// How long the first answer may take (home, then the away address)
    /// before "connecting" turns into "no signal".
    private let connectGrace: TimeInterval = 8
    @Published private(set) var aircraftCount: Int = 0
    /// In the ring, reported by a public network but not heard by this radar.
    @Published private(set) var notHeardCount: Int = 0
    /// Around the view, from the public network (roadmap 2.23).
    @Published private(set) var networkCount: Int = 0
    @Published private(set) var runwayGeoJSON: Data?
    @Published private(set) var isDemo = DemoFeed.isOn
    /// True while the radar is being read through its public (away) address.
    @Published private(set) var viaAway = false

    /// The aircraft whose details are open, by hex.
    @Published var selectedHex: String? {
        // a Compass belongs to the details it was opened from
        didSet { touched(); if let c = compass, c.onRadar, c.hex != selectedHex { compass = nil } }
    }
    /// The Compass open over an aircraft's details: which aircraft, and
    /// whether those are the radar screen's details (sheet or side panel) or
    /// Sky view's. Kept here rather than in the details so it outlives them:
    /// folding or unfolding an iPhone Duo moves the radar's details between a
    /// sheet and the side panel, and the Compass comes back over the new ones
    /// (#101). Which screen is kept too, so the side panel's details, still
    /// there under Sky view, never open a Compass Sky view's details asked for.
    struct CompassOpen: Equatable { let hex: String; let onRadar: Bool }
    @Published var compass: CompassOpen?
    /// Whether the details show in the side panel (true) or a sheet (false),
    /// as ContentView last laid them out. Not published: it is read only when
    /// a sheet closes, to tell a close the layout caused, which keeps what was
    /// open, from one the owner made (#101).
    var detailsInPanel = false

    /// How much each label says. Tapping a plane shows everything, so the
    /// default keeps the map readable.
    enum LabelMode: String, CaseIterable {
        case compact, full, off
        var next: LabelMode { Self.allCases[(Self.allCases.firstIndex(of: self)! + 1) % Self.allCases.count] }
        var symbol: String {
            switch self {
            case .compact: return "tag"
            case .full: return "tag.fill"
            case .off: return "tag.slash"
            }
        }
    }
    @Published var labelMode: LabelMode =
        LabelMode(rawValue: UserDefaults.standard.string(forKey: "radome.labelMode") ?? "") ?? .compact {
        didSet { UserDefaults.standard.set(labelMode.rawValue, forKey: "radome.labelMode") }
    }

    /// True when bearing/range should come from readsb's own r_dst/r_dir.
    /// Always false while a HOME_OVERRIDE is active — see NormalizedAircraft.
    private var trustPrecomputed: Bool { Self.homeOverride == nil }

    /// The radar's aircraft (its own, and the network's within its ring).
    private(set) var planes: [String: PlaneState] = [:]
    /// The network's aircraft around the view, when it looks beyond the radar
    /// or there is no radar (roadmap 2.23). An aircraft the radar also has is
    /// the radar's.
    private(set) var viewNetwork: [String: PlaneState] = [:]
    private var viewNetworkAskedAt = Date.distantPast
    private var viewNetworkAnsweredAt = Date.distantPast
    /// What the last question asked for, and how long to leave it.
    private var viewNetworkPlan: NetworkFeed.Plan?
    private var viewNetworkInterval: TimeInterval = 0
    /// When the view was last moved, zoomed or tapped.
    private var touchedAt = Date()
    private func touched() { touchedAt = Date() }
    private var isIdle: Bool { Date().timeIntervalSince(touchedAt) > Self.idleAfter }
    /// Every aircraft to draw.
    var allPlanes: [PlaneState] { Array(planes.values) + Array(viewNetwork.values) }
    /// Aircraft around the phone when it is away from the radar, from the
    /// public network, for Sky view (roadmap 2.5). Kept apart from `planes` so the
    /// radar, its counts and its alerts never mix them in.
    @Published var nearMe: [String: PlaneState] = [:]
    /// An aircraft by hex, wherever it came from.
    /// While Sky view asks for the aircraft around the phone itself, its copy
    /// is the fresh one.
    func plane(_ hex: String) -> PlaneState? {
        planes[hex] ?? (networkPaused ? nearMe[hex] ?? viewNetwork[hex] : viewNetwork[hex] ?? nearMe[hex])
    }
    /// Sky view is open and asking the network for the aircraft around the
    /// phone: the radar screen under it stops asking for its own, so the
    /// shared allowance pays for one question, not two (review,
    /// 2026-11-15). What the screen had is kept for when Sky view closes.
    var networkPaused: Bool { networkPauseOwner != nil }
    /// Whichever of Sky view's polling tasks holds the pause. A plain switch
    /// was turned off by the old task's ending after the new one had turned
    /// it on (the phone crossing into another 5 km square).
    @Published var networkPauseOwner: UUID?
    /// How far behind the radar's answer its receiver's list is, in seconds,
    /// by the radar's own clock; nil when the radar doesn't say (an older
    /// one, the demo).
    @Published private(set) var receiverLag: Double?
    /// The radar answers and its receiver is writing its list: "live" is
    /// true. A radar's web side goes on answering with the receiver stopped.
    var receiverReporting: Bool { (receiverLag ?? 0) < Self.receiverQuietS }
    static let receiverQuietS = 30.0
    private var lastGoodFetch: Date = .distantPast

    // Plain (non-Published) render-loop state, mutated directly from
    // RadarView's Canvas draw closure every frame — mirrors sweepAngle/
    // lastFrameTs living outside SwiftUI's diffing in the web version too.
    var sweepAngle: Double = 0
    var lastFrameTime: Date?

    let routeClient = RouteLookupClient()
    let typeClient = AircraftTypeClient()

    private var pollTask: Task<Void, Never>?

    /// The app is opening or coming back to the foreground: until the radar
    /// answers, the screen says it is connecting.
    func resume() {
        touched()
        if Date().timeIntervalSince(lastGoodFetch) > staleInterval {
            connecting = true
            connectingSince = Date()
            needTrails = true       // back after a while: the radar's trails again
            // The grace is kept by the clock (#86, 2026-10-26): it was only
            // checked when a fetch came back, so "connecting" lasted as long
            // as the slowest look-up, half a minute with the radar down.
            graceTask?.cancel()
            let grace = connectGrace
            graceTask = Task { [weak self] in
                try? await Task.sleep(for: .seconds(grace))
                guard let self, !Task.isCancelled, !self.connected else { return }
                self.connecting = false
            }
        }
    }
    private var graceTask: Task<Void, Never>?

    /// The radar's trails (#84), asked for once when the app opens or comes
    /// back after a while, so each aircraft's trail starts where the radar's
    /// does rather than when the app opened (the owner's ask, 2026-10-25).
    /// Kept a few minutes for aircraft that show up just after.
    private var needTrails = true
    private var radarTrails: (at: Date, points: [String: [[Double?]]])?

    private func seedTrails() async {
        guard let t = await AircraftFeedClient.fetchTrails() else { return }
        radarTrails = (Date(), t.trails)
        for p in planes.values { applyRadarTrail(to: p) }
        for p in viewNetwork.values { applyRadarTrail(to: p) }
    }

    private func applyRadarTrail(to p: PlaneState) {
        guard let rt = radarTrails, Date().timeIntervalSince(rt.at) < 300,
              let pts = rt.points[p.hex] else { return }
        var known = p.alt == .ground ? 0 : (p.alt.feetValue ?? 0)
        let fixes = pts.compactMap { q -> PlaneState.Fix? in
            guard q.count >= 4, let age = q[0], let lat = q[1], let lon = q[2] else { return nil }
            if let a = q[3] { known = a }       // an unknown altitude carries the last one
            return PlaneState.Fix(lat: lat, lon: lon, altFt: known, at: rt.at.addingTimeInterval(-age))
        }
        p.seedHistory(fixes)
    }

    func start() {
        resume()
        guard pollTask == nil else { return }
        Task { await typeClient.warmUp() }
        if home == nil, let cached = AircraftFeedClient.cachedHome?.home {
            home = cached
            loadRunways()
        }

        pollTask = Task { [weak self] in
            guard let self else { return }
            // With the radar's position kept, the first look at the radar
            // doesn't wait for it to be read again (#86, 2026-10-26): with the
            // radar out of reach that was a look-up and 8 s more of
            // "connecting" before the first try at the aircraft.
            if self.home == nil { await self.loadHome() } else { Task { await self.loadHome() } }
            while !Task.isCancelled {
                await self.pollOnce()
                try? await Task.sleep(nanoseconds: UInt64(self.currentFetchInterval * 1_000_000_000))
            }
        }
    }

    /// The radar the view reads is another one, or none (an unpair, an
    /// address typed in Settings): the old one's place, runways and aircraft
    /// are not the new one's. Its place is read again when it answers.
    func radarChanged() {
        guard !isDemo else { return }
        home = nil
        runwayGeoJSON = nil
        planes.removeAll()
        countRing()
        receiverLag = nil
    }

    /// Switch between the owner's radar and the demo recording.
    func setDemo(_ on: Bool) {
        DemoFeed.isOn = on
        isDemo = on
        WatchSync.shared.push()
        planes.removeAll()
        clearViewNetwork()
        countRing()
        selectedHex = nil
        home = nil
        runwayGeoJSON = nil
        resetView()
        Task { await loadHome() }
    }

    /// No radar: the sky around the phone from the public network, centered on
    /// you (roadmap 2.13). The one switch, on, and the view on the phone.
    func showAroundMe() {
        if DemoFeed.isOn { setDemo(false) }
        networkOn = true
        centreOnMe = true
        resume()
    }

    func stop() {
        pollTask?.cancel()
        pollTask = nil
    }

    // ---- home: the radar's position, remembered across launches -------------
    // (AircraftFeedClient.cachedHome: fetchReceiver keeps each one it reads)

    private func loadHome() async {
        if let override = Self.homeOverride {
            home = override
            loadRunways()
            return
        }
        guard hasRadar || DemoFeed.isOn else { return }
        do {
            // the same place as the kept one: its runways are already in hand
            if let coord = try await AircraftFeedClient.fetchReceiver(), coord != home {
                home = coord
                loadRunways()
            }
        } catch {
            // retried on the next poll cycle below
        }
    }

    private var runwaysTask: Task<Void, Never>?

    /// The runway outlines: the phone's copy at once, and the radar's (or,
    /// with neither, Overpass's) behind, only when that copy is old or
    /// missing (#87). Never in the way of the first look at the radar, which
    /// used to wait on Overpass (over a minute of "connecting" when it was
    /// overloaded, 2026-10-25).
    private func loadRunways() {
        guard let home else { return }
        let ring = ringNm
        if let kept = RunwayClient.cachedRunwayGeoJSON(center: home, rangeNm: ring) {
            runwayGeoJSON = kept.data
            if kept.fresh { return }
        }
        runwaysTask?.cancel()
        runwaysTask = Task { [weak self] in
            guard let data = await RunwayClient.fetchRunwayGeoJSON(center: home, rangeNm: ring),
                  let self, self.home == home else { return }
            self.runwayGeoJSON = data
        }
    }

    private func pollOnce() async {
        if hasRadar || DemoFeed.isOn {
            if home == nil { await loadHome() }
            await pollRadar()
        } else {
            connected = false
            connecting = false
            if !planes.isEmpty { planes.removeAll(); countRing() }
        }
        // The public network around the view, wherever the radar's own
        // picture does not reach: beyond its ring, when it cannot be reached,
        // when there is none, or when it is read through its public address,
        // which carries only what its own antenna hears (2026-12-11). In a
        // task of its own (#86, 2026-10-26): a wide view is up to nine
        // questions, and the radar's own aircraft stood still meanwhile.
        if networkPaused {
            // Sky view is asking; keep what the screen had
        } else if wantsViewNetwork {
            if networkTask == nil {
                networkTask = Task { [weak self] in
                    await self?.pollNetworkAroundView()
                    self?.networkTask = nil
                }
            }
        } else {
            noteNetwork(busy: false)
            clearViewNetwork()
        }
        autoCentre()
        checkStale()
    }

    /// The network's aircraft are put away on purpose. What was asked is
    /// forgotten too: the same view, back a moment later, counted as just
    /// asked and stayed empty for up to a minute (review, 2026-12-11).
    private func clearViewNetwork() {
        viewNetworkPlan = nil
        if networkCount != 0 { networkCount = 0 }
        guard !viewNetwork.isEmpty else { return }
        viewNetwork.removeAll()
        countRing()
    }

    private var networkTask: Task<Void, Never>?
    /// The public network has not answered the view for a while (offline, or
    /// the service down): said on screen, with the demo offered,
    /// rather than an empty map (#119).
    @Published private(set) var networkFailing = false
    private var networkFailures = 0
    /// The service said to come back later: said on screen, with what is
    /// already there left until it is too old (2026-12-11).
    @Published private(set) var networkBusy = false
    /// For Sky view, which asks for itself.
    func noteNetwork(busy: Bool) { if networkBusy != busy { networkBusy = busy } }
    private var wantsViewNetwork: Bool { networkOn && !DemoFeed.isOn && hasViewCentre && (!hasRadar || beyondRadar || !connected || viaAway) }
    /// The radar, for a view of the network near it (#88, 2026-10-26): its
    /// place while its polling answers, so that view comes from the copy
    /// the radar keeps for its own screen. Not for a view that would say
    /// where the phone is: the phone's position never goes to the radar, and
    /// around it the relay is asked, about a rounded area. That
    /// is a view centered on the phone, and, with the phone away from home,
    /// any view it is inside: a small drag clears centreOnMe and leaves the
    /// middle beside the phone (review, 2026-10-26). At home the phone is
    /// where the radar is, which the radar knows already. Nor at the radar's
    /// public address, which never has the network's aircraft (2026-12-11).
    private func radarForView(centre: Coordinate) -> Coordinate? {
        guard hasRadar, !DemoFeed.isOn, connected, !viaAway, Date().timeIntervalSince(lastGoodFetch) < staleInterval,
              !(centreOnMe && me != nil), let home else { return nil }
        if let me, NetLattice.nm(home.lat, home.lon, me.lat, me.lon) > Self.phoneAwayNm,
           NetLattice.nm(me.lat, me.lon, centre.lat, centre.lon) <= rangeNm { return nil }
        return home
    }
    /// Further than this from the radar, the phone is away from home, as
    /// Sky view counts it.
    private static let phoneAwayNm = 3.0

    private func pollRadar() async {
        do {
            let feed = try await AircraftFeedClient.fetchFeed(network: networkOn)
            let raw = feed.aircraft
            // both by the radar's own clock, so the phone's doesn't come into it
            let lag = (feed.now != nil && feed.heardAt != nil) ? feed.now! - feed.heardAt! : nil
            if lag != receiverLag { receiverLag = lag }
            lastGoodFetch = Date()
            connected = true
            connecting = false
            let away = !DemoFeed.isOn && Endpoint.shared.whereNow == .away
            if away != viaAway { viaAway = away }
            applyUpdate(raw)
            if needTrails && !DemoFeed.isOn {
                needTrails = false
                Task { await seedTrails() }
            }
        } catch {
            connected = false
            if Date().timeIntervalSince(connectingSince) > connectGrace { connecting = false }
        }
    }

    /// Away from the radar with the network on, put the view on the phone,
    /// once; back within the ring, put it back on the radar, once. In
    /// between the owner can move it wherever they like.
    private func autoCentre() {
        guard networkOn, !DemoFeed.isOn, hasRadar, let m = me, let h = home else { return }
        let far = Geo.haversineBearingRange(lat1: h.lat, lon1: h.lon, lat2: m.lat, lon2: m.lon).range > ringNm
        if far && !awayCentred {
            awayCentred = true
            if panCentre == nil && followHex == nil { centreOnMe = true }
        } else if !far && awayCentred {
            awayCentred = false
            if centreOnMe { centreOnMe = false }
        }
    }

    /// The network's aircraft around the middle of the view: again when the
    /// time is up, or soon after the view has left what was asked for.
    private func pollNetworkAroundView() async {
        let centre = viewCentre
        let radar = radarForView(centre: centre)
        // Through the radar's public address its ring is asked for whole,
        // however close the view: the header counts it.
        let half = viaAway && !beyondRadar ? max(rangeNm, ringNm + (viewFromRadar?.range ?? 0)) : rangeNm
        let plan = NetworkFeed.discs(around: centre, halfNm: half)
        let since = Date().timeIntervalSince(viewNetworkAskedAt)
        if let asked = viewNetworkPlan, plan.isWithin(asked, halfNm: half) {
            // what this view may wait: zoomed in, or touched again, it is due sooner
            let most = plan.isTiled ? Self.networkTiledInterval : isIdle ? Self.networkIdleInterval : Self.networkInterval
            guard since >= min(viewNetworkInterval, most) else { return }
        } else {
            // on the move: not a question for every step of the way
            // (sooner with nothing on screen to look at meanwhile)
            guard since >= (plan.isTiled && !viewNetwork.isEmpty ? 10 : 3) else { return }
        }
        viewNetworkAskedAt = Date()
        viewNetworkPlan = plan
        let look = await NetworkFeed.fetchView(around: centre, halfNm: half, radar: radar)
        noteNetwork(busy: look.busy)
        guard let list = look.aircraft else {
            if Date().timeIntervalSince(connectingSince) > connectGrace { connecting = false }
            // Busy: NetworkFeed holds its questions back itself, so this only looks again.
            viewNetworkInterval = look.busy || networkFailures < 3 ? Self.networkSoonInterval : Self.networkInterval
            networkFailures = look.busy ? 0 : networkFailures + 1
            let failing = networkFailures >= 2
            if failing != networkFailing { networkFailing = failing }
            return
        }
        viewNetworkInterval = look.fromRadar ? Self.networkSoonInterval
            : plan.isTiled && !look.partial ? Self.networkTiledInterval : isIdle ? Self.networkIdleInterval : Self.networkInterval
        viewNetworkAnsweredAt = Date()
        networkFailures = 0
        if networkFailing { networkFailing = false }
        // the radar's polling went on meanwhile: the view may be back on it
        guard wantsViewNetwork else { return }
        connecting = false
        // bearing and range are from the radar when there is one, else from
        // the phone: what the labels and the ring count read
        let origin = radarPlace ?? me ?? centre
        // each is carried on until the next answer: a minute off for a wide view
        let every = max(Self.networkInterval, viewNetworkInterval)
        var next: [String: PlaneState] = [:]
        for item in list {
            let raw = item.raw
            guard planes[raw.hex] == nil,
                  let n = NormalizedAircraft.normalize(raw, home: origin, trustPrecomputed: false) else { continue }
            let p = viewNetwork[raw.hex] ?? { let q = PlaneState(hex: raw.hex, from: n, reportedAt: item.reportedAt, every: every); applyRadarTrail(to: q); return q }()
            p.apply(n, reportedAt: item.reportedAt, every: every)
            p.fromView = true
            if let r = item.extra.r { p.reg = r }
            if p.typeLabel == nil, let t = item.extra.t { p.typeLabel = t }
            next[raw.hex] = p
        }
        if look.partial {
            // part of a wide view didn't answer: its aircraft stay until too old
            for (hex, p) in viewNetwork where next[hex] == nil && planes[hex] == nil
                && Date().timeIntervalSince(p.lastSeen) < Self.networkDropInterval {
                if let c = p.coordinate, plan.holds(c.lat, c.lon) { next[hex] = p }
            }
        }
        viewNetwork = next
        networkCount = next.count
        countRing()
        if let h = followHex, plane(h) == nil { followHex = nil }
    }

    private func applyUpdate(_ list: [RawAircraft]) {
        var seen = Set<String>()

        for raw in list {
            guard let n = NormalizedAircraft.normalize(raw, home: home, trustPrecomputed: trustPrecomputed) else { continue }
            seen.insert(n.hex)

            if let existing = planes[n.hex] {
                existing.apply(n)
            } else if let fromNetwork = viewNetwork.removeValue(forKey: n.hex) {
                // the radar now hears what the network reported: keep its trail
                fromNetwork.apply(n)
                fromNetwork.fromView = false
                planes[n.hex] = fromNetwork
            } else {
                let p = PlaneState(hex: n.hex, from: n)
                applyRadarTrail(to: p)
                planes[n.hex] = p
            }

            // The core feed has already looked these up, once, on the radar;
            // a route the radar sent is used as it is, never asked again.
            let fromFeed = raw.feedOperator != nil
            if n.airlineIcao != nil && !fromFeed && raw.feedRoute == nil {
                // The position stays on the phone: it only decides whether
                // the route is plausible (#118). None yet: plausible.
                routeClient.queueLookup(callsign: n.cs, lat: n.lat, lon: n.lon)
            }

            let hex = n.hex
            if planes[hex]?.typeLabel == nil && !fromFeed {
                Task {
                    if let label = await typeClient.lookupType(hex: hex) {
                        self.planes[hex]?.typeLabel = label
                    }
                }
            }
        }

        planes = planes.filter { seen.contains($0.key) }
        countRing()
        // A followed aircraft that has left the picture: back to the radar.
        if let h = followHex, plane(h) == nil { followHex = nil }
    }

    /// The header's counts: what the radar hears within its ring, and what
    /// only the network reports there, whichever way that came. Away from
    /// home the radar leaves it out and the app asks for it itself. With the
    /// radar out of reach nobody knows what it hears, so those don't count.
    private func countRing() {
        let heard = planes.values.filter { $0.range <= ringNm && !$0.isNetwork }.count
        let notHeard = planes.values.filter { $0.range <= ringNm && $0.isNetwork }.count
            + (radarPlace == nil || !radarAnswers ? 0 : viewNetwork.values.filter { $0.range <= ringNm }.count)
        if heard != aircraftCount { aircraftCount = heard }
        if notHeard != notHeardCount { notHeardCount = notHeard }
    }

    private var radarAnswers: Bool { Date().timeIntervalSince(lastGoodFetch) <= staleInterval }
    /// The radar is there to hear it, it is within the ring, and only the
    /// network reports it. Elsewhere "not heard by this radar" says nothing,
    /// or nobody knows (review, 2026-12-11).
    func isNotHeard(_ p: PlaneState) -> Bool {
        // measured here: Sky view's own copies have their range from the phone
        guard p.isNetwork, !isDemo, radarAnswers, let r = radarPlace, let c = p.coordinate else { return false }
        return NetLattice.nm(r.lat, r.lon, c.lat, c.lon) <= ringNm
    }

    /// The aircraft under a tap: its label first (the big target), then the
    /// nearest blip within a finger's width. Positions are the ones RadarView
    /// drew last frame, in the same coordinate space as the tap.
    func plane(at point: CGPoint) -> PlaneState? {
        let visible = allPlanes.filter { $0.labelX != nil || hypot($0.anchorX - point.x, $0.anchorY - point.y) < 60 }
        if let hit = visible.first(where: {
            guard let x = $0.labelX, let y = $0.labelY else { return false }
            return CGRect(x: x, y: y, width: $0.labelW, height: $0.labelH).insetBy(dx: -6, dy: -6).contains(point)
        }) { return hit }
        let nearest = visible.min { hypot($0.anchorX - point.x, $0.anchorY - point.y) < hypot($1.anchorX - point.x, $1.anchorY - point.y) }
        if let n = nearest, hypot(n.anchorX - point.x, n.anchorY - point.y) < 30 { return n }
        return nil
    }

    private func checkStale() {
        let now = Date()
        if now.timeIntervalSince(lastGoodFetch) > dropInterval, !planes.isEmpty {
            planes.removeAll()
            countRing()
        }
        if !networkPaused, now.timeIntervalSince(viewNetworkAnsweredAt) > Self.networkDropInterval, !viewNetwork.isEmpty {
            viewNetwork.removeAll()
            networkCount = 0
            countRing()
        }
    }

    /// The radar has not answered for a while (the network's aircraft, when
    /// they are what the view shows, keep it from reading as "no signal").
    var isStale: Bool {
        !connecting && (!connected || Date().timeIntervalSince(lastGoodFetch) > staleInterval)
    }
    /// Nothing at all under the view.
    var isEmptyView: Bool { isStale && viewNetwork.isEmpty }
}
