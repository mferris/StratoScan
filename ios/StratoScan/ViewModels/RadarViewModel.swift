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
    /// The aircraft being followed, chosen from its details: marked on the
    /// radar and kept track of, beyond the radar's range too (#147). Whether
    /// the view stays on it is followCentred: a drag, RESET VIEW or the
    /// location arrow moves the view and the follow goes on (#147 follow-up,
    /// 2026-12-17: the map can be looked round without losing it).
    @Published var followHex: String? { didSet { touched(); followChanged(from: oldValue) } }
    /// The view is kept on the followed aircraft. Set by a new follow and by
    /// the follow chip's recenter button; cleared by a drag, RESET VIEW and
    /// centring on the phone, never by closing the details or a pinch, which
    /// zooms round the aircraft (#147 follow-up, 2026-12-17).
    @Published private(set) var followCentred = false {
        didSet {
            touched()
            // the view is the aircraft's: where it was moved to is let go
            if followCentred { centreOnMe = false; panCentre = nil }
            // Taken off it with nowhere else to rest (no radar, no location:
            // in flight), the view holds still where the aircraft is now
            // rather than drifting with one it is no longer on (#147
            // follow-up review, 2026-12-17).
            else if oldValue { holdViewOffFollow() }
            // saved when it changes, not twice for one Follow (review, 2026-12-17)
            if followCentred != oldValue { keepFollow() }
        }
    }
    /// The followed aircraft as last reported, kept apart from the aircraft
    /// themselves (#147, 2026-12-17). A phone put to sleep came back with the
    /// network's aircraft all dropped as too old, and the follow with them:
    /// from this the app works out where it should be by now and looks for
    /// it there. Kept on the phone across launches too (followKey).
    struct FollowedFix: Codable, Equatable {
        let hex: String
        var cs: String
        var lat: Double
        var lon: Double
        /// Its reported track and ground speed. Without a track it is looked
        /// for where it was, in a disc that grows with its speed.
        var track: Double?
        var speed: Double?
        /// When it was there, and when it was last in an answer.
        var at: Date
        var seenAt: Date
        /// When it went missing; nil while the answers have it.
        var searchingSince: Date?
        /// The view's range while following, to come back to after a relaunch.
        var rangeNm: Double
        /// The view was on it (followCentred); nil in one kept by an older build.
        var centred: Bool? = nil
    }
    /// Published: hasViewCentre and the view's middle read it.
    @Published private(set) var followFix: FollowedFix?
    /// The followed aircraft is missing and is being looked for around where
    /// it should be by now: the screen says the place is an estimate.
    @Published private(set) var followSearching = false
    /// Center the view on this phone instead of the radar (roadmap 2.7).
    /// The follow goes on, with the view on the phone (#147 follow-up).
    @Published var centreOnMe = false { didSet { touched(); if centreOnMe { followCentred = false }; if centreOnMe != oldValue { dropDetailsShift() } } }
    /// Where this phone is, when the owner has asked to be shown. Stays on the phone.
    @Published var me: Coordinate? { didSet { phoneFound(was: oldValue); autoCentre() } }
    /// Where the owner has dragged or pinched the view to; nil means the
    /// radar (or the phone, when there is no radar). Anywhere in the world
    /// (roadmap 2.23): the view is a map, the radar's own aircraft cover its
    /// ring and the public network covers the rest.
    @Published var panCentre: Coordinate? { didSet { touched(); dropDetailsShift() } }
    /// How far the picture is raised to keep the open details' aircraft above
    /// their sheet, in the view's radii (#224): given back when they close,
    /// or when the view goes elsewhere, and part of panCentre once the owner
    /// moves the map.
    @Published private(set) var detailsShift = 0.0
    private var shiftTask: Task<Void, Never>?
    func shiftForDetails(to target: Double, still: Bool = false) {
        shiftTask?.cancel()
        let from = detailsShift
        guard target != from else { return }
        if still { detailsShift = target; return }
        shiftTask = Task { [weak self] in
            for i in 1...14 {
                try? await Task.sleep(for: .milliseconds(16))
                guard !Task.isCancelled, let self else { return }
                let left = 1 - Double(i) / 14
                self.detailsShift = i == 14 ? target : target + (from - target) * left * left
            }
        }
    }
    private func dropDetailsShift() {
        shiftTask?.cancel()
        if detailsShift != 0 { detailsShift = 0 }
    }
    /// A radar is paired or configured. Without one the view is the sky
    /// around the phone from the public network (roadmap 2.13).
    @Published var hasRadar = true
    /// Off the view's resting place. Without a radar that place is the
    /// phone, so being centered on it is not "zoomed" (#121): RESET VIEW came
    /// up for the welcome's "live aircraft around you" alone.
    var isZoomed: Bool { abs(rangeNm - restRangeNm) > 0.01 || panCentre != nil || followCentred || (centreOnMe && me != nil && !restsOnPhone) }
    /// With no radar and no demo the view's resting place is the phone; the
    /// demo rests on its recording's place, as a radar does on its own.
    var restsOnPhone: Bool { !hasRadar && !isDemo }
    /// Kept on an aircraft or the phone: the center is theirs, not the owner's.
    var centreIsLocked: Bool { followCentred || (centreOnMe && me != nil) }

    func setRange(_ nm: Double) { rangeNm = min(Self.maxRangeNm, max(Self.minRangeNm, nm)) }
    /// Back to the radar at its ring. A follow goes on, marked, with the
    /// chip's recenter button to go back to it (#147 follow-up, 2026-12-17).
    /// With neither a radar nor a location that is the start place (#211).
    func resetView() {
        let somewhere = hasViewCentre
        followCentred = false
        centreOnMe = false
        panCentre = nil
        // off a followed aircraft or a place gone to, before the wait for a
        // location is over: there is nothing else to go back to (#211)
        if somewhere, needsPlace { openStartPlace() }
        rangeNm = restRangeNm
        // back at rest: a location found now may have the view, unless an
        // aircraft is still followed or its details are open (#211)
        personMoved = followHex != nil || selectedHex != nil
    }

    // ---- with no radar and no location (#211, 2026-12-17) --------------------
    //
    // In an airliner's seat there is no GPS fix: the app said "FINDING YOU…"
    // for good, with drags and pinches dead and the network never asked. Now
    // the map opens at a start place (StartPlaces) when no fix has come within
    // fixWaitS of the view needing one, and at once when none is coming. It is
    // a resting place like the radar's. A fix that comes later moves the view
    // to the phone only if the person has not moved it or opened anything.

    /// Where the map rests with neither a radar nor a location; nil until it
    /// is needed, and again once either is there.
    @Published private(set) var startPlace: Place?
    /// How long a fix is waited for.
    static let fixWaitS: TimeInterval = 10
    /// Wider than the radar's ring: nothing says the place kept on the phone
    /// is near an airport, and this shows traffic anyway.
    static let startRangeNm = 40.0
    /// The range the view rests at.
    var restRangeNm: Double { atStartPlace ? Self.startRangeNm : ringNm }
    /// The view's resting place is the start place.
    var atStartPlace: Bool { startPlace != nil && me == nil && radarPlace == nil && !isDemo }
    /// The map is up and is not about where the person is, nor their radar:
    /// the header says so, and distances from here mean nothing.
    var withoutLocation: Bool { me == nil && radarPlace == nil && !isDemo && hasViewCentre }
    /// The view rests on the phone, for the words "around you".
    var aroundMe: Bool { me != nil && !followCentred && (centreOnMe || panCentre == nil && radarPlace == nil) }

    /// No location is coming: refused in iOS, "Use my location" is off, or
    /// iOS's yes has lapsed (PhoneLocation.notComing).
    var locationOff = false {
        didSet {
            guard locationOff != oldValue else { return }
            if locationOff {
                // at once, not when the location next says so
                if centreOnMe { centreOnMe = false }
                if awayCentred { awayCentred = false }
                if me != nil { me = nil }
            } else {
                endPlaceWait()      // it has its time to be found
            }
            checkPlace()
        }
    }
    /// The first launch's welcome is up: nothing has been asked for yet, so
    /// there is no wait to count.
    var placeWaitHeld = false { didSet { if placeWaitHeld != oldValue { endPlaceWait(); checkPlace() } } }
    /// In the background iOS gives no fixes, so that time is not the wait's.
    private var placeWaitAsleep = false
    private var placeNeededSince: Date?
    private var fixWaitTask: Task<Void, Never>?
    /// The person has moved the map, zoomed it, followed an aircraft, gone to
    /// a place or opened an aircraft's details since it last came to rest.
    private(set) var personMoved = false

    /// Nothing to rest the view on: no radar's place, no location. A radar is
    /// given its time to answer first, as the footer gives it.
    private var needsPlace: Bool {
        !isDemo && radarPlace == nil && me == nil && startPlace == nil && (!hasRadar || !connecting)
    }

    /// Looks at what the view rests on: run whenever that may have changed,
    /// and at every poll. Opens the start place when its time has come.
    func checkPlace(now: Date = Date()) {
        if me != nil || radarPlace != nil { leaveStartPlace(); keptBefore = nil }
        guard needsPlace, !placeWaitHeld, !placeWaitAsleep else { endPlaceWait(); return }
        // none is coming: at once (not over a radar that does answer, whose
        // place is a moment away)
        if locationOff || !wantsLocation, !(hasRadar && connected) { openStartPlace(); return }
        if let since = placeNeededSince {
            if now.timeIntervalSince(since) >= Self.fixWaitS { openStartPlace() }
            return
        }
        placeNeededSince = now
        fixWaitTask = Task { [weak self] in
            try? await Task.sleep(for: .seconds(Self.fixWaitS))
            guard !Task.isCancelled else { return }
            self?.checkPlace()
        }
    }
    private func endPlaceWait() {
        placeNeededSince = nil
        fixWaitTask?.cancel()
        fixWaitTask = nil
    }

    /// "Look around now", during the wait, and the welcome's way on without a
    /// location. A fix is still welcome when it comes.
    func lookAround() { if needsPlace { openStartPlace() } }

    private func openStartPlace() {
        endPlaceWait()
        // where the view is now is the person's, if they or a follow put it
        // there: the start place is then only what RESET VIEW goes back to
        let resting = panCentre == nil && !followCentred
        personMoved = !resting || followHex != nil || selectedHex != nil
        startPlace = keptBefore.map { StartPlaces.now(kept: $0) } ?? StartPlaces.now()
        keptBefore = nil
        if resting, abs(rangeNm - ringNm) < 0.01 { rangeNm = Self.startRangeNm }
    }

    /// The phone or the radar has been found: the view goes there, or stays
    /// where it is if the person has been looking round.
    private func leaveStartPlace() {
        guard let s = startPlace else { return }
        if panCentre == nil, !followCentred, !(centreOnMe && me != nil) {
            if personMoved { panCentre = s.coordinate } else { rangeNm = ringNm }
        }
        startPlace = nil
    }

    /// The phone's location arrived, moved or went.
    private func phoneFound(was: Coordinate?) {
        guard (me == nil) != (was == nil) else { return }
        if me != nil, centreOnMe {
            // the arrow was tapped before there was a fix: there now
            panCentre = nil
            if radarPlace == nil { rangeNm = ringNm }
        }
        checkPlace()
    }

    /// The app has left the screen: where the map is is kept, and a wait for
    /// a fix starts again when it is back.
    func leaveScreen() {
        if !ridingSanta { keepPlace() }
        placeWaitAsleep = true
        endPlaceWait()
    }

    /// Where the map is, for the next start (StartPlaces: on the phone only,
    /// to a tenth of a degree). Not while it is kept on an aircraft, whose
    /// place that is, nor at a start place nobody has moved from.
    private func keepPlace() {
        guard !isDemo, !followCentred, panCentre != nil || radarPlace != nil || me != nil else { return }
        // Moved before there is a start place (Go to, a follow stopped, in
        // the wait): what was kept until then is still the one to open, or
        // RESET VIEW would go to where the view is (#211 review, 2026-12-17).
        if startPlace == nil, me == nil, radarPlace == nil, keptBefore == nil { keptBefore = .some(StartPlaces.kept) }
        StartPlaces.keep(keptCentre)
    }
    /// The place kept on the phone (or that there was none) before the view
    /// was moved with no start place yet.
    private var keptBefore: Coordinate??

    /// The place last gone to, for the header while the view is still on it.
    private var wentTo: Place?
    /// "Go to a place": the view there, at the ring's range. A follow goes
    /// on, with the view off it, as after a drag.
    func goTo(_ p: Place) {
        personMoved = true
        followCentred = false
        centreOnMe = false
        ridingSanta = false
        panCentre = p.coordinate
        rangeNm = ringNm
        wentTo = p
    }
    /// What the view is on, when that has a name. A place gone to keeps its
    /// name while the middle is within half the range of it, or 40 nm of it
    /// zoomed far out.
    var placeName: String? {
        guard let at = panCentre else { return atStartPlace && !followCentred ? startPlace?.name : nil }
        guard let w = wentTo, w.name != nil else { return nil }
        let o = Geo.localOffset(of: w.coordinate, from: at)
        return hypot(o.east, o.north) <= min(rangeNm * 0.5, 40) ? w.name : nil
    }
    /// "near Paris", for a view moved to somewhere without a name of its own:
    /// with no radar and no location the header's one line of where the map is
    /// turned to bare coordinates at the first pinch (#211 review, 2026-12-17).
    /// Worked out again only when the middle has moved a mile or two.
    var nearName: String? {
        let at = keptCentre
        if let n = lastNear {
            let o = Geo.localOffset(of: n.at, from: at)
            if hypot(o.east, o.north) < 2 { return n.name }
        }
        let name = AirportTable.nearest(at, within: 40).map { "near " + $0.shortCity }
        lastNear = (at, name)
        return name
    }
    private var lastNear: (at: Coordinate, name: String?)?

    // ---- following, and the view on it (#147 follow-up, 2026-12-17) ----------

    /// Follow this aircraft, with the view on it. The only way a follow is
    /// taken up with the view on it: a relaunch sets the view as it was, and
    /// a moment with the view locked cleared the view on the phone (#147
    /// follow-up review, 2026-12-17).
    ///
    /// Never an aircraft whose operator asked not to be tracked (#152): it
    /// is not followed in any build. The details do not offer it either.
    func follow(_ hex: String) {
        guard !isHidden(hex) else { return }
        personMoved = true
        followHex = hex
        followCentred = true
    }
    /// An aircraft found by its tail number or address (#219), anywhere the
    /// network sees it, far from the radar and the person too: put on the
    /// map as one of the network's aircraft, followed with the view on it,
    /// and its details opened. From there the follow keeps it fresh as it
    /// moves, with or without a radar (pollNetworkAroundFollow), and lets
    /// it go as any other. False for a hidden one, or one with no position.
    @discardableResult
    func showFound(_ item: NetworkFeed.Item) -> Bool {
        let raw = item.raw
        guard !WatchRules.isHidden(dbFlags: raw.dbFlags), !isHidden(raw.hex), let lat = raw.lat, let lon = raw.lon,
              let n = NormalizedAircraft.normalize(raw, home: radarPlace ?? me ?? Coordinate(lat: lat, lon: lon),
                                                   trustPrecomputed: false) else { return false }
        if planes[raw.hex] == nil {
            let every = Self.networkInterval
            let p = viewNetwork[raw.hex] ?? {
                let q = PlaneState(hex: raw.hex, from: n, reportedAt: item.reportedAt, every: every)
                applyRadarTrail(to: q)
                return q
            }()
            p.apply(n, reportedAt: item.reportedAt, every: every)
            p.fromView = true
            if let r = item.extra.r { p.reg = r }
            if p.typeLabel == nil, let t = item.extra.t { p.typeLabel = t }
            viewNetwork[raw.hex] = p
            countRing()
        }
        follow(raw.hex)
        guard followHex == raw.hex else { return false }
        selectedHex = raw.hex
        return true
    }

    /// One already on the map, by any of an airline flight's `callsigns` or
    /// by its tail number: its address. Never a hidden one.
    func onMap(callsigns: [String], tail: String?) -> String? {
        let key = tail.map(WatchTracker.tailKey) ?? ""
        for on in networkOn ? [planes, viewNetwork, nearMe] : [planes] {
            for p in on.values where !isHidden(p.hex) {
                if p.cs.lowercased() != p.hex, callsigns.contains(WatchMatch.normalCallsign(p.cs)) { return p.hex }
                if !key.isEmpty, p.reg.map(WatchTracker.tailKey) == key { return p.hex }
            }
        }
        return nil
    }
    /// Follow one on the map, with its details open, as one the network found.
    func showOnMap(_ hex: String) {
        follow(hex)
        if followHex == hex { selectedHex = hex }
    }

    /// One aircraft by its tail number or address, asked of the relay
    /// (#219): any signed phone may ask, paired with a radar or not.
    func findAircraft(tail: String?, hex: String?) async -> RelayClient.Find {
        if let hex { return await RelayClient().find(hex: hex) }
        return await RelayClient().find(reg: tail ?? "")
    }

    /// This phone's own answers already say the aircraft is hidden (#152):
    /// by its address, or by an aircraft on hand showing that tail number.
    func knowsHidden(tail: String?, hex: String?) -> Bool {
        if let hex, isHidden(hex) { return true }
        guard let t = tail.map(WatchTracker.tailKey), !t.isEmpty else { return false }
        return [planes, viewNetwork, nearMe].contains { list in
            list.values.contains { $0.reg.map(WatchTracker.tailKey) == t && isHidden($0.hex) }
        }
    }

    /// The aircraft database flags this aircraft as one not to track (the
    /// FAA's LADD list or a privacy address), by the radar's word or, for
    /// the network's aircraft, the relay's. False where nobody has said: a
    /// radar older than the flags sends none.
    func isHidden(_ hex: String) -> Bool {
        #if PUBLIC_BUILD
        if PublicBuild.isKnownHidden(hex) { return true }       // it is in none of the lists
        #endif
        return [planes[hex], viewNetwork[hex], nearMe[hex]].contains { WatchRules.isHidden(dbFlags: $0?.dbFlags) }
    }
    #if PUBLIC_BUILD
    /// One already on screen that a later answer said is hidden (the radar
    /// didn't know, the network did) goes at once, with its follow and its
    /// details.
    private func dropHidden() {
        if let h = followHex, PublicBuild.isKnownHidden(h) { endFollow() }
        if let h = selectedHex, PublicBuild.isKnownHidden(h) { selectedHex = nil }
        let gone = Set(allPlanes.map(\.hex) + nearMe.keys).filter(PublicBuild.isKnownHidden)
        guard !gone.isEmpty else { return }
        planes = planes.filter { !gone.contains($0.key) }
        viewNetwork = viewNetwork.filter { !gone.contains($0.key) }
        nearMe = nearMe.filter { !gone.contains($0.key) }
        networkCount = viewNetwork.count
        countRing()
    }
    #endif
    /// The follow chip's recenter: the view back on the followed aircraft,
    /// at the zoom it has now.
    func recentreOnFollow() {
        guard followHex != nil else { return }
        leaveTogether()
        followCentred = true
    }
    /// The owner ends the follow (the chip's stop, Stop following in the
    /// details). The view stays where the aircraft was rather than jumping
    /// back to the radar at the follow's zoom; RESET VIEW is there for that.
    func stopFollowing() { endFollow() }
    /// While following: every other aircraft is left off the map (#232). Kept
    /// for the next follow; with nothing followed it does nothing.
    @Published var followOnly = UserDefaults.standard.bool(forKey: "stratoscan.followOnly") {
        didSet { UserDefaults.standard.set(followOnly, forKey: "stratoscan.followOnly") }
    }
    /// The aircraft put away, for a look at the weather: the same few stay as
    /// with the others hidden. Not kept: the app opens with its aircraft.
    @Published var aircraftHidden = false { didSet { touched(); noteNetwork(busy: false) } }
    var othersHidden: Bool { aircraftHidden || followOnly && followHex != nil }
    /// Both eyes: one beside a follow, one over the color key. Whichever hid
    /// the aircraft, either brings them all back.
    func toggleOthers() {
        if othersHidden { followOnly = false; aircraftHidden = false } else if followHex != nil { followOnly = true } else { aircraftHidden = true }
    }
    /// Sky view is open: it shows the view's own aircraft.
    var skyOpen = false
    /// Hidden aircraft are not asked about: but for Sky view, and while one
    /// that only the view's question finds has its details open.
    private var viewAtRest: Bool {
        guard othersHidden, !skyOpen else { return false }
        guard let h = selectedHex, h != followHex else { return true }
        return planes[h] != nil || viewNetwork[h] == nil
    }
    /// The aircraft still drawn, and still there to tap, with the others
    /// hidden: the followed one, the owner's own flights and a tapped one.
    /// nil: every one of them is.
    var onlyShown: Set<String>? {
        guard othersHidden else { return nil }
        return Set([followHex, selectedHex].compactMap { $0 } + WatchMapShape.live(watchMarks).compactMap(\.hex))
    }
    /// The view is riding along with Santa (SantaRide): the network is not
    /// asked about the places he passes, nor is where he is kept as the map's.
    var ridingSanta = false
    /// A follow ended by the owner or given up: the view kept on it stays
    /// where the aircraft was (or should be by now), the same either way
    /// (#147 follow-up review, 2026-12-17). Another radar and the demo end
    /// a follow with followHex = nil, and their own view.
    private func endFollow() {
        if followCentred, hasViewCentre { panCentre = viewCentre }
        followHex = nil
    }
    /// The view off the followed aircraft with nowhere else to be: no
    /// radar, no location yet, nowhere it was moved to (#147 follow-up
    /// review, 2026-12-17).
    private func holdViewOffFollow() {
        guard !followCentred, panCentre == nil, radarPlace == nil, me == nil, followHex != nil,
              let e = followEstimate() else { return }
        panCentre = e
    }
    /// The location arrow (#121). Without a radar: back to the phone at the
    /// usual range, every time (it only moved the middle, which hardly
    /// showed zoomed out, and a second tap did nothing at all). With one:
    /// the toggle between the phone and the radar, and on the phone, a view
    /// wider than the ring comes back to it, as Maps does.
    func tapLocationArrow() {
        // the view leaves the followed aircraft; the follow goes on (#147 follow-up)
        followCentred = false
        // Not found yet, and nothing else to rest on: the view stays, and
        // goes to the phone when it is (phoneFound, #211).
        if me == nil, radarPlace == nil {
            centreOnMe = true
            checkPlace()
            return
        }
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
    /// The arrow is filled while the view is on the phone, which has to have
    /// been found (#211: it was filled at a start place).
    var onPhone: Bool { me != nil && (restsOnPhone ? (!isZoomed || centreOnMe && panCentre == nil && !followCentred) : centreOnMe) }

    /// Zoom to `nm`, keeping the spot at `anchor` where it is on screen, the
    /// way Maps does. `anchor` is measured from the middle of the view in
    /// radii (x right, y down); `from` is the range and center when the pinch
    /// began. Around the middle when the view is kept on something: a pinch
    /// while following zooms round the aircraft and stays on it (#147 follow-up).
    func zoom(to nm: Double, anchor: CGPoint, from: (range: Double, centre: Coordinate)) {
        // no map yet: nothing to zoom, as there is nothing to drag (#211)
        guard hasViewCentre else { return }
        let newRange = min(Self.maxRangeNm, max(Self.minRangeNm, nm))
        personMoved = true
        viewMovedAt = Date()
        dropWaitingArrow()
        guard !centreIsLocked else { rangeNm = newRange; return }
        let spot = Geo.moved(from.centre, east: Double(anchor.x) * from.range, north: -Double(anchor.y) * from.range)
        rangeNm = newRange
        panCentre = Geo.moved(spot, east: -Double(anchor.x) * newRange, north: Double(anchor.y) * newRange)
    }

    /// The location arrow was tapped with no location yet, and the person has
    /// since gone on to something else: a fix, hours later perhaps, no longer
    /// takes the view (#211 review, 2026-12-17).
    private func dropWaitingArrow() { if centreOnMe, me == nil { centreOnMe = false } }

    // ---- the owner's flights, all in the view (#259) ---------------------------

    /// The view that shows them all, and the range it was at before. It
    /// holds only while the view is still that one: a drag, a pinch, RESET
    /// VIEW, a follow or the arrow moves it, and it is over with no word
    /// from any of them.
    private var together: (centre: Coordinate, range: Double, before: Double, whole: Bool)?
    var showingTogether: Bool {
        guard let t = together else { return false }
        return !followCentred && !centreOnMe && panCentre == t.centre && rangeNm == t.range
    }
    /// They are farther apart than the widest view holds.
    var togetherTooFar: Bool { showingTogether && together?.whole == false }

    /// Move the view so every one of `spots` is in `room`, the part of the
    /// screen with nothing over it. The follow goes on. `again`: the same
    /// view kept up with them as they fly, which is not the owner's touch
    /// and does nothing until they have moved enough to see, nor while the
    /// picture is raised over the details (#224): it would drop back.
    func showTogether(_ spots: [Coordinate], size: CGSize, room: CGRect, radius: CGFloat, again: Bool = false) {
        guard hasViewCentre, !again || showingTogether && detailsShift == 0,
              let fit = Self.fit(spots, size: size, room: room, radius: radius) else { return }
        let before = showingTogether ? (together?.before ?? rangeNm) : rangeNm
        let touched = touchedAt
        if again {
            let o = Geo.localOffset(of: fit.centre, from: keptCentre)
            guard hypot(o.east, o.north) > rangeNm * 0.01 || abs(fit.range / rangeNm - 1) > 0.01 else { return }
        } else {
            personMoved = true
            viewMovedAt = Date()
            ridingSanta = false
        }
        followCentred = false
        centreOnMe = false
        panCentre = fit.centre
        rangeNm = fit.range
        together = (fit.centre, fit.range, before, fit.whole)
        if again { touchedAt = touched }
    }
    /// Fewer than two of them are left in the air: the view stays where it
    /// is, and is no longer said to be of them all.
    func endTogether() {
        guard together != nil else { return }
        objectWillChange.send()
        together = nil
    }
    /// From them all to one: back at the range the view had before.
    func leaveTogether() {
        guard showingTogether, let t = together else { return }
        together = nil
        setRange(t.before)
    }

    /// The nearest it goes in for flights close to one another.
    static let togetherMinNm = 10.0
    /// The middle and range that put every spot in `room` of a screen of
    /// `size` whose `radius` points show the range.
    static func fit(_ spots: [Coordinate], size: CGSize, room: CGRect, radius: CGFloat) -> (centre: Coordinate, range: Double, whole: Bool)? {
        guard let first = spots.first, radius > 0, size.width > 0, size.height > 0 else { return nil }
        // a strip between the header and the footer will do; with less than
        // that, the whole screen but its edges
        let r = room.width >= 80 && room.height >= 24 ? room : CGRect(origin: .zero, size: size).insetBy(dx: 48, dy: 32)
        guard r.width > 0, r.height > 0 else { return nil }
        var centre = first
        var range = togetherMinNm
        var whole = true
        // The map's flat picture is a little different from each middle:
        // a few rounds, each measured from the middle the last one found.
        for _ in 0..<4 {
            let at = spots.map { Geo.localOffset(of: $0, from: centre) }
            let e = at.map(\.east), n = at.map(\.north)
            let perPoint = max((e.max()! - e.min()!) / Double(r.width), (n.max()! - n.min()!) / Double(r.height))
            range = min(maxRangeNm, max(togetherMinNm, perPoint * Double(radius)))
            whole = perPoint * Double(radius) <= maxRangeNm
            let k = range / Double(radius)
            centre = Geo.moved(centre, east: (e.max()! + e.min()!) / 2 - Double(r.midX - size.width / 2) * k,
                               north: (n.max()! + n.min()!) / 2 + Double(r.midY - size.height / 2) * k)
        }
        return (centre, range, whole)
    }

    // ---- the fingers (RadarView) ---------------------------------------------
    //
    // What a pinch or a drag measures from is read at its first change with a
    // map to move, not when the fingers went down: in the wait for a location
    // there is none, and fingers held while it opened threw it to 0°N 0°E,
    // and that place was then kept (#211 review, 2026-12-17).

    /// Where a pinch began, and how far it was open by then.
    struct PinchStart { let range: Double; let centre: Coordinate; let anchor: CGPoint; let magnification: Double }
    /// `centred`: the view was kept on the followed aircraft when the drag began.
    struct DragStart { let translation: CGSize; let centre: Coordinate; let centred: Bool }

    func pinch(_ start: inout PinchStart?, to magnification: Double, anchor: CGPoint) {
        guard hasViewCentre, magnification > 0 else { return }
        let s = start ?? PinchStart(range: rangeNm, centre: viewCentre, anchor: anchor, magnification: magnification)
        if start == nil { start = s }
        zoom(to: s.range * s.magnification / magnification, anchor: s.anchor, from: (s.range, s.centre))
    }
    /// `radius`: the view's, in points, which the range reaches.
    func drag(_ start: inout DragStart?, to translation: CGSize, radius: Double) {
        guard hasViewCentre, radius > 0 else { return }
        let s = start ?? DragStart(translation: translation, centre: viewCentre, centred: followCentred)
        if start == nil { start = s }
        let perPoint = rangeNm / radius
        pan(to: Geo.moved(s.centre, east: -Double(translation.width - s.translation.width) * perPoint,
                          north: Double(translation.height - s.translation.height) * perPoint))
    }

    /// Move the view's center: a drag takes the view off what it was kept
    /// on. A followed aircraft stays followed, marked and kept track of,
    /// while the owner looks round (#147 follow-up, 2026-12-17).
    func pan(to c: Coordinate) {
        // Nowhere to move from yet (no radar, no location): a drag started
        // at 0°N 0°E and left the view in the sea off Africa, the
        // "location is off" card and its demo button gone (#119).
        guard hasViewCentre else { return }
        personMoved = true
        viewMovedAt = Date()
        followCentred = false
        centreOnMe = false
        panCentre = c
    }

    /// The middle of the screen on the ground: what the view is kept on, or
    /// south of it while the picture is raised over the details (#224). For
    /// drawing and the fingers; counts and questions go by keptCentre.
    var viewCentre: Coordinate {
        detailsShift == 0 ? keptCentre : Geo.moved(keptCentre, east: 0, north: -detailsShift * rangeNm)
    }
    /// What the view is kept on: the followed aircraft, the phone, the
    /// spot the owner moved to, or the radar.
    var keptCentre: Coordinate {
        if followCentred, let h = followHex {
            // Missing: where it should be by now, not where it was last (#147).
            if followSearching, let e = followEstimate() { return e }
            if let p = planes[h] ?? viewNetwork[h], let c = p.displayCoordinate { return c }
            // In neither for a moment (seen only in Sky view's list, say):
            // still where it should be, never 0°N 0°E (#147 review, 2026-12-17).
            if let e = followEstimate() { return e }
        }
        if centreOnMe, let m = me { return m }
        // A follow taken up again with the view off it, and nowhere else to
        // be (no radar, no location yet): still its estimate, never 0°N 0°E.
        if panCentre == nil, radarPlace == nil, me == nil, startPlace == nil, followHex != nil, let e = followEstimate() { return e }
        return panCentre ?? radarPlace ?? me ?? startPlace?.coordinate ?? Coordinate(lat: 0, lon: 0)
    }
    /// The radar's place, while there is a radar (or the demo's recording).
    /// A radar unpaired a moment ago leaves its place behind: without this
    /// the view stayed there and called it "around you" (review, 2026-11-15).
    private var radarPlace: Coordinate? { (hasRadar || isDemo) ? home : nil }

    /// The view has somewhere to be. Without a radar it has none until the
    /// phone's location arrives or the owner moves the map: until then its
    /// center was 0°N 0°E, in the sea off Africa, and the public network was
    /// asked for the aircraft there (2026-11-15). Nor is it for long: the
    /// start place is somewhere to be (#211, 2026-12-17).
    var hasViewCentre: Bool { panCentre != nil || radarPlace != nil || me != nil || startPlace != nil || followFix != nil }

    /// Where a plane is relative to the middle of the view, in nm east and
    /// north on the view's own flat map (Geo.localOffset).
    func offset(_ p: PlaneState) -> (east: Double, north: Double)? {
        guard let c = p.displayCoordinate else { return nil }
        return Geo.localOffset(of: c, from: viewCentre)
    }
    /// How far a plane is from the middle of the view, in nm.
    func distanceFromCentre(_ p: PlaneState) -> Double {
        guard let c = p.displayCoordinate else { return .infinity }
        let o = Geo.localOffset(of: c, from: keptCentre)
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
        return Geo.haversineBearingRange(lat1: home.lat, lon1: home.lon, lat2: keptCentre.lat, lon2: keptCentre.lon)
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

    /// The view is at rest on the radar, and would go to the phone if that
    /// turned out to be away (#236, 2026-12-23). Where it was found last may
    /// be from an earlier opening, so `me` has no say.
    var mayGoToPhone: Bool {
        networkOn && !isDemo && hasRadar && home != nil && !awayCentred
            && panCentre == nil && !followCentred && !personMoved
    }
    /// The app has just opened: worth a look at where the phone is, if that
    /// is already allowed, without waiting for the radar to answer or not.
    var wantsLook: Bool { connecting && mayGoToPhone }
    /// Out of the radar's ring.
    func isAway(_ c: Coordinate) -> Bool {
        guard let h = home else { return false }
        return Geo.haversineBearingRange(lat1: h.lat, lon1: h.lon, lat2: c.lat, lon2: c.lon).range > ringNm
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

    @Published private(set) var home: Coordinate? { didSet { if home != oldValue { checkPlace() } } }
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
        didSet { touched(); if selectedHex != nil { personMoved = true; dropWaitingArrow() }; if let c = compass, c.onRadar, c.hex != selectedHex { compass = nil }; askRoute() }
    }
    /// The details of one of the network's aircraft ask for its route
    /// (#328): only the aircraft the radar sends were asked about, so one
    /// beyond the ring had no From and To. One callsign at a time, as its
    /// details open, so a wide view's thousands are never all asked. The
    /// position stays on the phone, as in applyUpdate.
    private func askRoute() {
        guard let h = selectedHex, planes[h] == nil, let p = plane(h), p.airlineIcao != nil,
              !p.fromFeed, p.feedRoute == nil else { return }
        routeClient.queueLookup(callsign: p.cs, lat: p.lat, lon: p.lon)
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
    /// What the last whole answer put on screen: the view's own part of it,
    /// where a wider disc was asked for a follow. Nothing after an answer
    /// with a part missing (viewCovers).
    private var viewNetworkShown: NetworkFeed.Plan?
    private var viewNetworkInterval: TimeInterval = 0
    /// When the view was last moved, zoomed or tapped.
    private var touchedAt = Date()
    private func touched() { touchedAt = Date() }
    /// When the fingers last zoomed or dragged the view.
    private var viewMovedAt = Date.distantPast
    /// The network is asked about a view once it has been still this long. A
    /// zoom out asked about every width it passed through, up to nine
    /// questions each, and was refused for it (2026-12-27).
    static let viewSettleS: TimeInterval = 1
    static func viewSettled(movedAt: Date, now: Date) -> Bool {
        // (a move still to come is the phone's clock set back)
        !(0..<viewSettleS).contains(now.timeIntervalSince(movedAt))
    }
    private var isIdle: Bool { Date().timeIntervalSince(touchedAt) > Self.idleAfter }
    /// Every aircraft to draw.
    var allPlanes: [PlaneState] { Array(planes.values) + Array(viewNetwork.values) }
    /// Aircraft around the phone when it is away from the radar, from the
    /// public network, for Sky view (roadmap 2.5). Kept apart from `planes` so the
    /// radar, its counts and its alerts never mix them in.
    @Published var nearMe: [String: PlaneState] = [:] { didSet { followSeenNearMe() } }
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
    /// The pointer at the screen's edge toward the followed aircraft, as last
    /// drawn, while it is off the screen: a tap on it puts the view back on
    /// it, and the follow chip tells VoiceOver it is off the screen (#147
    /// follow-up review, 2026-12-17).
    var followPointerRect: CGRect?
    /// What the map draws for each watched flight and aircraft (#161). Plain,
    /// not published: the canvas reads it every frame. Written by the
    /// watches' tracker.
    var watchMarks: [WatchMark] = []
    /// Where turbulence is expected on a watched flight's way, by its watch
    /// (#256). Plain too; written by TurbulenceWatch.
    var turbulence: [UUID: [TurbulenceAhead.Stretch]] = [:]
    /// What the color key names that only RadarView knows is on the screen
    /// (#222): a watched one's ring, an estimate, a watched flight's path, an
    /// airline badge. Published, so the key changes with the map, but only
    /// when it changes, and after the frame that found it (never from
    /// inside a view update).
    struct KeyMarks: Equatable {
        var watched = false
        var estimate = false
        var path = false
        var turbulence = false
        var badge = false
    }
    @Published private(set) var keyMarks = KeyMarks()
    func mapDrew(_ marks: KeyMarks) {
        guard marks != keyMarks else { return }
        DispatchQueue.main.async { [weak self] in
            if let self, self.keyMarks != marks { self.keyMarks = marks }
        }
    }
    /// Called at the end of every poll, for the watches' tracker.
    var onTick: (() -> Void)?

    let routeClient = RouteLookupClient()
    let flightClient = FlightLookupClient()
    let typeClient = AircraftTypeClient()

    private var pollTask: Task<Void, Never>?

    /// The app is opening or coming back to the foreground: until the radar
    /// answers, the screen says it is connecting.
    func resume() {
        touched()
        // Only an absence counts as one: Control Center, or iOS's own question
        // about the location, also ends in a "back", and with a radar out of
        // reach that began its grace and the wait for a fix over again
        // (#211 review, 2026-12-17).
        let back = placeWaitAsleep || !everResumed || !hasRadar
        everResumed = true
        placeWaitAsleep = false
        // Time asleep is not time spent looking (#147 review, 2026-12-17): a
        // follow that was being looked for when the phone was locked had used
        // up its 30 minutes before the first question after waking. Only the
        // 2 hour limit from its last report counts the time away.
        if followSearching, followFix != nil {
            followFix?.searchingSince = Date()
            keepFollow()
        }
        if back, Date().timeIntervalSince(lastGoodFetch) > staleInterval {
            connecting = true
            connectingSince = Date()
            needTrails = true       // back after a while: the radar's trails again
            // an aircraft looked at before that has no say in where it opens (#236)
            if hasRadar, panCentre == nil, followHex == nil, selectedHex == nil { personMoved = false }
            // The grace is kept by the clock (#86, 2026-10-26): it was only
            // checked when a fetch came back, so "connecting" lasted as long
            // as the slowest look-up, half a minute with the radar down.
            graceTask?.cancel()
            let grace = connectGrace
            graceTask = Task { [weak self] in
                try? await Task.sleep(for: .seconds(grace))
                guard let self, !Task.isCancelled, !self.connected else { return }
                self.connecting = false
                self.checkPlace()
            }
        }
        checkPlace()
    }
    private var graceTask: Task<Void, Never>?
    private var everResumed = false

    /// The radar's trails (#84), asked for once when the app opens or comes
    /// back after a while, so each aircraft's trail starts where the radar's
    /// does rather than when the app opened (2026-10-25).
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
        restoreFollow()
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
        // The follow ends with the radar it was taken up on (#147 review,
        // 2026-12-17): an unpaired app showed "LOOKING FOR" instead of the
        // view around the phone. This also forgets the follow kept on the
        // phone. Before the place goes, and the follow's zoom with it: the
        // start place opened as if the person had moved the map (#211 review).
        if followCentred { rangeNm = restRangeNm }
        followHex = nil
        home = nil
        runwayGeoJSON = nil
        planes.removeAll()
        countRing()
        receiverLag = nil
        // A radar paired while the map was without one: its own sky, wherever
        // the map had been moved to meanwhile. Until it answers the map stays
        // at the start place (#211, 2026-12-17).
        if hasRadar, startPlace != nil {
            panCentre = nil
            rangeNm = restRangeNm
            personMoved = false
        }
        checkPlace()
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
        // RESET VIEW no longer ends a follow (#147 follow-up): the demo does,
        // as it always has
        followHex = nil
        // nor is the start place the demo's, or the demo's place the start
        // (#211): after it, the phone is looked for again
        startPlace = nil
        panCentre = nil
        resetView()
        checkPlace()
        Task { await loadHome() }
    }

    /// No radar: the sky around the phone from the public network, centered on
    /// you (roadmap 2.13). The one switch, on, and the view on the phone.
    func showAroundMe() {
        if DemoFeed.isOn { setDemo(false) }
        networkOn = true
        // with no location to be had, the start place, not a wait (#211)
        if !locationOff { centreOnMe = true }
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

    /// The runway outlines, from the app's own table, read in the background:
    /// never in the way of the first look at the radar.
    private func loadRunways() {
        guard let home else { return }
        let ring = ringNm
        runwaysTask?.cancel()
        runwaysTask = Task { [weak self] in
            let data = await RunwayClient.geoJSON(center: home, rangeNm: ring)
            guard let self, self.home == home else { return }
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
        // hidden, with no radar: there is no first answer to wait for
        if othersHidden, !hasRadar, connecting { connecting = false }
        // The public network around the view, wherever the radar's own
        // picture does not reach: beyond its ring, when it cannot be reached,
        // when there is none, or when it is read through its public address,
        // which carries only what its own antenna hears (2026-12-11). In a
        // task of its own (#86, 2026-10-26): a wide view is up to nine
        // questions, and the radar's own aircraft stood still meanwhile.
        if networkPaused {
            // Sky view is asking; keep what the screen had
        } else if wantsViewNetwork || wantsFollowNetwork {
            // The radar's own picture covers the view, and only the followed
            // aircraft, out of it, is asked about (#147 follow-up).
            if !wantsViewNetwork { clearViewNetwork() }
            if networkTask == nil {
                networkTask = Task { [weak self] in
                    await self?.pollNetworkAroundView()
                    // (not yet, for a watched flight looked for for half an hour, #170)
                    if self?.followAskDue ?? true { await self?.pollNetworkAroundFollow() }
                    #if PUBLIC_BUILD
                    self?.dropHidden()
                    #endif
                    self?.networkTask = nil
                }
            }
        } else {
            noteNetwork(busy: false)
            clearViewNetwork()
        }
        autoCentre()
        checkStale()
        checkFollow()
        checkPlace()
        keepPlace()
        #if PUBLIC_BUILD
        dropHidden()
        #endif
        onTick?()
    }

    /// The network's aircraft are put away on purpose. What was asked is
    /// forgotten too: the same view, back a moment later, counted as just
    /// asked and stayed empty for up to a minute (review, 2026-12-11).
    private func clearViewNetwork() {
        viewNetworkPlan = nil
        viewNetworkShown = nil
        if networkCount != 0 { networkCount = 0 }
        guard !viewNetwork.isEmpty else { return }
        // The followed aircraft stays, while the network may still find it
        // (#147): the view near the radar asks the radar instead.
        let kept = networkOn && !DemoFeed.isOn ? followHex.flatMap { viewNetwork[$0] } : nil
        viewNetwork.removeAll()
        if let kept { viewNetwork[kept.hex] = kept }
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
    /// While the followed aircraft is being looked for with the view on it,
    /// the network is asked round its estimate wherever that is, near the
    /// radar too (#147).
    /// With them hidden (viewAtRest) the followed one has a small question of
    /// its own.
    private var wantsViewNetwork: Bool { networkOn && !DemoFeed.isOn && !viewAtRest && hasViewCentre && (!hasRadar || beyondRadar || !connected || viaAway || followSearching && followCentred) }
    /// The followed aircraft, with the view off it, that the radar does not
    /// hear: only the network can say where it is (#147 follow-up,
    /// 2026-12-17). Asked about in a small question of its own when the
    /// view's does not cover it (pollNetworkAroundFollow).
    private var wantsFollowNetwork: Bool {
        guard networkOn, !DemoFeed.isOn, !followCentred || viewAtRest, let h = followHex else { return false }
        return planes[h] == nil
    }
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
        guard networkOn, !DemoFeed.isOn, hasRadar, let m = me, home != nil else { return }
        let far = isAway(m)
        if far && !awayCentred {
            awayCentred = true
            // nor from under someone looking at an aircraft (#236)
            guard !personMoved else { return }
            // never a view the owner keeps on a followed aircraft
            if panCentre == nil && !followCentred { centreOnMe = true }
        } else if !far && awayCentred {
            awayCentred = false
            if centreOnMe { centreOnMe = false }
        }
    }

    /// The network's aircraft around the middle of the view: again when the
    /// time is up, or soon after the view has left what was asked for.
    private func pollNetworkAroundView() async {
        if ridingSanta { connecting = false; return }
        // only the followed aircraft wants the network (pollNetworkAroundFollow)
        guard wantsViewNetwork else { return }
        // still being zoomed or dragged: asked about where it ends up
        guard Self.viewSettled(movedAt: viewMovedAt, now: Date()) else { return }
        let centre = keptCentre
        let radar = radarForView(centre: centre)
        // Through the radar's public address its ring is asked for whole,
        // however close the view: the header counts it.
        let viewHalf = viaAway && !beyondRadar ? max(rangeNm, ringNm + (viewFromRadar?.range ?? 0)) : rangeNm
        // A followed aircraft that is missing is asked for in a disc wide
        // enough for how far it may have gone; the view keeps its own zoom,
        // and the rest of what the wider disc holds is left out (#147).
        let half = max(viewHalf, followSearchHalfNm ?? 0)
        let shown = half > viewHalf ? NetworkFeed.discs(around: centre, halfNm: viewHalf) : nil
        let plan = NetworkFeed.discs(around: centre, halfNm: half)
        let since = Date().timeIntervalSince(viewNetworkAskedAt)
        if let asked = viewNetworkPlan, plan.isWithin(asked, halfNm: half) {
            // what this view may wait: zoomed in, or touched again, it is due sooner
            // (a watched flight looked for for half an hour: every 60 s, #170)
            let most = plan.isTiled ? Self.networkTiledInterval : followSearchLong ? Self.followLongInterval
                : isIdle || followSearchSlow ? Self.networkIdleInterval : Self.networkInterval
            guard since >= min(viewNetworkInterval, most) else { return }
        } else {
            // on the move: not a question for every step of the way
            // (sooner with nothing on screen to look at meanwhile)
            guard since >= (plan.isTiled && !viewNetwork.isEmpty ? 10 : 3) else { return }
        }
        viewNetworkAskedAt = Date()
        viewNetworkPlan = plan
        // The follow this question was asked for (#147 review, 2026-12-17):
        // one taken up while it was on its way was not looked for in it.
        let askedFollow = followHex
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
            : plan.isTiled && !look.partial ? Self.networkTiledInterval : followSearchLong ? Self.followLongInterval
            : isIdle || followSearchSlow ? Self.networkIdleInterval : Self.networkInterval
        viewNetworkAnsweredAt = Date()
        viewNetworkShown = look.partial ? nil : shown ?? plan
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
        var followedHere = false
        for item in list {
            let raw = item.raw
            // the rest of a wider answer is left out before any work on it
            if let shown, raw.hex != followHex, let la = raw.lat, let lo = raw.lon, !shown.holds(la, lo) { continue }
            guard planes[raw.hex] == nil,
                  let n = NormalizedAircraft.normalize(raw, home: origin, trustPrecomputed: false) else { continue }
            if raw.hex == followHex { followedHere = true }
            let p = viewNetwork[raw.hex] ?? { let q = PlaneState(hex: raw.hex, from: n, reportedAt: item.reportedAt, every: every); applyRadarTrail(to: q); return q }()
            p.apply(n, reportedAt: item.reportedAt, every: every)
            p.fromView = true
            if let r = item.extra.r { p.reg = r }
            if p.typeLabel == nil, let t = item.extra.t { p.typeLabel = t }
            if p.typeCode == nil { p.typeCode = AircraftArt.typeCode(item.extra.t) }
            next[raw.hex] = p
        }
        if look.partial {
            // part of a wide view didn't answer: its aircraft stay until too old
            for (hex, p) in viewNetwork where next[hex] == nil && planes[hex] == nil
                && Date().timeIntervalSince(p.lastSeen) < Self.networkDropInterval {
                if let c = p.coordinate, (shown ?? plan).holds(c.lat, c.lon) { next[hex] = p }
            }
        }
        // The followed aircraft is kept through an answer that missed it,
        // however old, and looked for (#147): one gap in the network's
        // picture, or a phone asleep for a few minutes, ended the follow.
        // checkFollow gives up on it in the end.
        if let h = followHex, next[h] == nil, planes[h] == nil, let p = viewNetwork[h] {
            next[h] = p
        }
        viewNetwork = next
        networkCount = next.count
        countRing()
        if let h = followHex, planes[h] == nil {
            if followedHere, let p = next[h] { followSeen(p) }
            // Missing from a whole answer (a disc that didn't answer may hold
            // it) that was asked for this follow, round where it should be,
            // and not heard of for a while: one gap in the network's picture
            // no longer flips the screen to "LOOKING FOR" and back. A phone
            // back from sleep is still looked for at once, by checkFollow
            // (#147 review, 2026-12-17).
            else if !look.partial, h == askedFollow,
                    followEstimate().map({ plan.holds($0.lat, $0.lon) }) ?? true,
                    Date().timeIntervalSince(followLastHeard(h)) > Self.followGraceS {
                followMissed()
            }
        }
    }

    /// When the followed aircraft was last asked about on its own.
    private var followAskedAt = Date.distantPast
    /// Where to ask about the followed aircraft with the view off it: its
    /// blip, or, missing, where it should be by now.
    private var followAskAt: Coordinate? {
        guard let h = followHex else { return nil }
        if !followSearching, let c = viewNetwork[h]?.coordinate { return c }
        return followEstimate()
    }

    /// The followed aircraft with the view off it (#147 follow-up,
    /// 2026-12-17): the owner drags the map away to look round, and it is
    /// still kept fresh, and still looked for when it goes missing. When
    /// the view's own question covers where it is, that answer does both.
    /// Otherwise one small question round it, on the view's own cadence and
    /// the shared allowance's terms: the smallest disc while it is found
    /// (as Sky view's), as wide as the search while it is missing. Only it
    /// is taken from the answer; the rest is not on the screen.
    private func pollNetworkAroundFollow() async {
        guard wantsFollowNetwork, let h = followHex, let at = followAskAt else { return }
        let reach = followSearchReachNm
        // The view's question already does it: round its blip, or, missing,
        // all the way round its estimate. Holding the estimate is not enough:
        // a view moved near it at 5 nm searched those 5 nm, not the 106 nm
        // it may have gone (#147 follow-up review, 2026-12-17).
        if wantsViewNetwork, let asked = viewNetworkPlan,
           reach.map({ Self.planCovers(asked, at: at, reach: $0) }) ?? asked.holds(at.lat, at.lon) { return }
        let every = isIdle || followSearchSlow ? Self.networkIdleInterval : Self.networkInterval
        guard Date().timeIntervalSince(followAskedAt) >= every else { return }
        followAskedAt = Date()
        let look = await NetworkFeed.fetchView(around: at, halfNm: reach ?? 1, radar: radarForView(centre: at))
        // Only ever says busy: the view's own question, a moment before, says
        // when it is not, and the flag flickered (review, 2026-12-17).
        // With the view asking nothing, this is all there is to go by.
        if wantsViewNetwork { if look.busy { noteNetwork(busy: true) } } else {
            noteNetwork(busy: look.busy)
            networkFailures = look.busy || look.aircraft != nil ? 0 : networkFailures + 1
            if networkFailing != (networkFailures >= 2) { networkFailing.toggle() }
        }
        // the follow, and where the view is, as they are now the answer is in
        guard let list = look.aircraft, followHex == h, wantsFollowNetwork else { return }
        if let item = list.first(where: { $0.raw.hex == h }),
           let n = NormalizedAircraft.normalize(item.raw, home: radarPlace ?? me ?? at, trustPrecomputed: false) {
            let p = viewNetwork[h] ?? { let q = PlaneState(hex: h, from: n, reportedAt: item.reportedAt, every: every); applyRadarTrail(to: q); return q }()
            p.apply(n, reportedAt: item.reportedAt, every: every)
            p.fromView = true
            if let r = item.extra.r { p.reg = r }
            if p.typeLabel == nil, let t = item.extra.t { p.typeLabel = t }
            if p.typeCode == nil { p.typeCode = AircraftArt.typeCode(item.extra.t) }
            viewNetwork[h] = p
            countRing()
            followSeen(p)
        } else if !look.partial, Date().timeIntervalSince(followLastHeard(h)) > Self.followGraceS {
            // missing from a whole answer round where it should be, for a
            // while: looked for, as with the view on it
            followMissed()
        }
    }

    /// `plan` reaches `reach` nm all round `at`: a disc holds the whole
    /// circle, a grid the whole square round it.
    static func planCovers(_ plan: NetworkFeed.Plan, at: Coordinate, reach: Double) -> Bool {
        if !plan.isTiled { return NetLattice.nm(plan.centre.lat, plan.centre.lon, at.lat, at.lon) + reach <= plan.coveredNm }
        let o = Geo.localOffset(of: at, from: plan.centre)
        return abs(o.east) + reach <= plan.coveredNm && abs(o.north) + reach <= plan.coveredNm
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
                    // the type's code, description and wake class too, for
                    // its picture when there is no photo of it (#216)
                    guard let info = await typeClient.lookupTypeInfo(hex: hex), let p = self.planes[hex] else { return }
                    if let label = info.label { p.typeLabel = label }
                    if let code = info.code { p.typeCode = code }
                    if let d = info.desc { p.typeDesc = d }
                    if let w = info.wtc { p.wtc = w }
                }
            }
            #if PUBLIC_BUILD
            // A radar older than the flags doesn't say who is hidden. Its type
            // database does: read for that too, and dropHidden acts on it.
            if raw.dbFlags == nil && !DemoFeed.isOn { Task { _ = await typeClient.lookupTypeInfo(hex: hex) } }
            #endif
        }

        // A followed aircraft the radar no longer hears goes on in the
        // network's picture, which is asked for around it, instead of the
        // follow ending at the edge of the ring (#147).
        if networkOn, !DemoFeed.isOn, let h = followHex, !seen.contains(h), let p = planes[h] {
            p.fromView = true
            viewNetwork[h] = p
        }
        planes = planes.filter { seen.contains($0.key) }
        countRing()
        if let h = followHex {
            if let p = planes[h] { followSeen(p) }
            // Gone from the picture: looked for, or with the network off (or
            // in the demo) nothing could find it, so back to the radar.
            else if plane(h) == nil { followMissed() }
        }
    }

    /// The header's counts: what the radar hears within its ring, and what
    /// only the network reports there, whichever way that came. Away from
    /// home the radar leaves it out and the app asks for it itself. With the
    /// radar out of reach nobody knows what it hears, so those don't count.
    private func countRing() {
        let heard = planes.values.filter { $0.range <= ringNm && !$0.isNetwork }.count
        // A followed aircraft being looked for is kept on with its old range,
        // but nobody reports it: not "not heard by this radar" (#147 review).
        let lost = followSearching ? followHex : nil
        let notHeard = planes.values.filter { $0.range <= ringNm && $0.isNetwork }.count
            + (radarPlace == nil || !radarAnswers ? 0 : viewNetwork.values.filter { $0.range <= ringNm && $0.hex != lost }.count)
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
        let only = onlyShown
        let visible = allPlanes.filter { only?.contains($0.hex) ?? true }.filter { $0.labelX != nil || hypot($0.anchorX - point.x, $0.anchorY - point.y) < 60 }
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
            // The radar gone quiet: the followed aircraft goes on in the
            // network's picture, to be looked for there (#147).
            if networkOn, !DemoFeed.isOn, let h = followHex, let p = planes[h] { p.fromView = true; viewNetwork[h] = p }
            planes.removeAll()
            countRing()
        }
        // Too old to show, except the followed aircraft, which is looked for
        // instead (#147): a phone asleep for two minutes dropped it here.
        let kept = followHex.flatMap { viewNetwork[$0] }
        if !networkPaused, now.timeIntervalSince(viewNetworkAnsweredAt) > Self.networkDropInterval, viewNetwork.count > (kept == nil ? 0 : 1) {
            viewNetwork.removeAll()
            if let kept { viewNetwork[kept.hex] = kept }
            networkCount = viewNetwork.count
            countRing()
        }
    }

    // ---- following beyond what is in hand (#147, 2026-12-17) -----------------

    /// No word of the followed aircraft for this long, and it is looked for:
    /// the slowest view is asked every 60 s, and a phone back from sleep has
    /// nothing newer than when it went to sleep.
    static let followQuietS: TimeInterval = 90
    /// Looked for this long with no sighting, it is given up. Counted from
    /// the app's last return to the screen, not across a sleep.
    static let followSearchMaxS: TimeInterval = 30 * 60
    /// Missing from an answer, it is looked for only once no answer has had
    /// it for this long: one gap in the network's picture is not enough.
    static let followGraceS: TimeInterval = 30
    /// Looked for this long, the network is asked half as often.
    static let followSlowAfterS: TimeInterval = 3 * 60
    /// The widest search that still fits one of the relay's shared discs:
    /// asked for half x 1.3 and the slack, and past the relay's 160 nm grid
    /// (GRID_NM in relay/src/aircraft.js) it fetches a disc for this phone
    /// alone, counted against the radar's day, every 15 s (#147 review,
    /// 2026-12-17). 106 nm.
    static let followSearchMaxHalfNm = ((160 - NetworkFeed.areaSlackNm) / 1.3).rounded(.down)
    /// Carried on from its last report this long at most; past it, it is
    /// given up, and a follow kept across a relaunch is not taken up again.
    static let followMaxS: TimeInterval = 2 * 3600
    private static let followKey = "stratoscan.follow"
    private var followSavedAt = Date.distantPast

    /// Where the followed aircraft should be by now: its last report carried
    /// along its track at its ground speed, as RadarView carries a blip.
    ///
    /// A watched flight that is missing is where its watch works it out to
    /// be, which bends toward its destination and slows near it (#170), not
    /// straight on along its last track.
    func followEstimate(at now: Date = Date()) -> Coordinate? {
        guard let f = followFix else { return nil }
        if followSearching, let m = followMark, m.estimated, let p = m.position, p.count == 2 {
            return Coordinate(lat: p[0], lon: p[1])
        }
        var la = f.lat, lo = f.lon
        if let kt = f.speed, kt >= 40, let track = f.track {
            let nm = kt * min(Self.followMaxS, max(0, now.timeIntervalSince(f.at))) / 3600
            let rad = track * .pi / 180
            la += nm / 60 * cos(rad)
            lo += nm / 60 * sin(rad) / max(0.2, cos(la * .pi / 180))
        }
        la = max(-85, min(85, la))
        if lo > 180 { lo -= 360 } else if lo < -180 { lo += 360 }
        return Coordinate(lat: la, lon: lo)
    }

    /// How far round the estimate to ask while it is missing: as far as it
    /// may have gone, and a margin, in one shared disc at most
    /// (followSearchMaxHalfNm). Further than that the estimate itself is the
    /// best guess there is.
    private var followSearchReachNm: Double? {
        guard followSearching, let f = followFix else { return nil }
        let gone = (f.speed ?? 0) * min(Self.followMaxS, max(0, Date().timeIntervalSince(f.at))) / 3600
        return min(Self.followSearchMaxHalfNm, gone * 1.25 + 20)
    }
    /// The view's own question widened to that, while the view is on the
    /// estimate: never narrower than the view. With the view elsewhere the
    /// search is a question of its own (#147 follow-up).
    private var followSearchHalfNm: Double? {
        guard followCentred, let reach = followSearchReachNm else { return nil }
        return max(rangeNm, reach)
    }

    /// Looked for a few minutes already: asked every 30 s, not every 15 s.
    private var followSearchSlow: Bool {
        guard followSearching, let since = followFix?.searchingSince else { return false }
        return Date().timeIntervalSince(since) > Self.followSlowAfterS
    }

    /// A watched flight is not given up after half an hour of looking
    /// (checkFollow): from then on it is asked about every 60 s, not every
    /// 30 s (#170). An ocean crossing is hours of it.
    static let followLongInterval: TimeInterval = 60
    private var followSearchLong: Bool {
        guard followSearching, followThroughGaps, let since = followFix?.searchingSince else { return false }
        return Date().timeIntervalSince(since) > Self.followSearchMaxS
    }
    /// The followed aircraft's own question (pollNetworkAroundFollow) may be
    /// asked now: it keeps its own pace, and this only holds it to every
    /// 60 s once a watched flight has been looked for for half an hour.
    private var followAskDue: Bool {
        !followSearchLong || Date().timeIntervalSince(followAskedAt) >= Self.followLongInterval
    }

    /// When the followed aircraft was last in any answer: its blip's, or
    /// the kept report's, which Sky view's own list keeps fresh too.
    private func followLastHeard(_ h: String) -> Date {
        max((planes[h] ?? viewNetwork[h])?.lastSeen ?? .distantPast,
            followFix?.hex == h ? followFix?.seenAt ?? .distantPast : .distantPast)
    }

    /// Sky view asks the network round the phone itself, and the main
    /// view's polling waits meanwhile: a followed aircraft in its list is
    /// seen there (#147 review, 2026-12-17), so closing Sky view does not
    /// start looking for one it was showing a moment ago.
    private func followSeenNearMe() {
        guard let h = followHex, let p = nearMe[h] else { return }
        // the radar's own copy leads, but any copy that says hidden ends the follow
        if planes[h] != nil { if isHidden(h) { endFollow() }; return }
        followSeen(p)
    }

    /// The followed aircraft's name for the screen.
    var followName: String {
        guard let h = followHex else { return "" }
        let cs = (planes[h] ?? viewNetwork[h])?.cs ?? followFix?.cs ?? ""
        return cs.trimmingCharacters(in: .whitespaces).isEmpty ? h.uppercased() : cs
    }

    private func fix(of p: PlaneState) -> FollowedFix? {
        guard let lat = p.lat, let lon = p.lon else { return nil }
        return FollowedFix(hex: p.hex, cs: p.cs, lat: lat, lon: lon,
                           track: p.realHdg != nil && p.fixAt != nil ? p.hdg : nil,
                           speed: p.alt.isGround ? nil : p.speed,
                           at: p.fixAt ?? p.lastSeen, seenAt: p.lastSeen, searchingSince: nil, rangeNm: rangeNm)
    }

    private func followChanged(from old: String?) {
        guard followHex != old else { return }
        // another aircraft is asked about at once (pollNetworkAroundFollow)
        followAskedAt = .distantPast
        if let h = followHex {
            // Taken up again from a relaunch: what was kept is the one to use.
            // The view is not put on it here: follow(_:) does that, and a
            // relaunch sets it as it was (#147 follow-up review, 2026-12-17).
            guard followFix?.hex != h else { return }
            followFix = (planes[h] ?? viewNetwork[h] ?? nearMe[h]).flatMap { fix(of: $0) }
            if followSearching { followSearching = false }
            // follow(_:) puts the view on it next, and that change keeps it:
            // one save for one Follow (review, 2026-12-17)
            if followCentred { keepFollow() }
        } else {
            followFix = nil
            if followSearching { followSearching = false }
            if followCentred { followCentred = false }
            UserDefaults.standard.removeObject(forKey: Self.followKey)
        }
    }

    /// In a fresh answer: what it is doing now, and no longer missing.
    /// One that turns out to be hidden is let go there and then, as if the
    /// owner had stopped following it (#152): a follow kept from before the
    /// radar knew, or taken up before its flags arrived.
    private func followSeen(_ p: PlaneState) {
        guard p.hex == followHex else { return }
        if WatchRules.isHidden(dbFlags: p.dbFlags) { endFollow(); return }
        guard let f = fix(of: p) else { return }
        let was = followSearching
        followFix = f
        if was { followSearching = false }
        keepFollow(now: was)
    }

    /// Not in an answer: looked for round where it should be by now. With
    /// nothing that could find it (the network off, the demo), the follow
    /// ends there, as it always has.
    private func followMissed() {
        guard let h = followHex, !followSearching else { return }
        guard networkOn, !DemoFeed.isOn, var f = followFix ?? (planes[h] ?? viewNetwork[h]).flatMap({ fix(of: $0) }) else {
            endFollow()
            return
        }
        f.searchingSince = Date()
        followFix = f
        followSearching = true
        // Its blip is left as it was: RadarView draws it faint at the
        // estimate, with no line from its last report (#147 review,
        // 2026-12-17), so it never reads as a live position.
        keepFollow(now: true)
    }

    /// Every poll: missing for long enough is looked for, and looked for for
    /// too long is given up. Not while Sky view asks the network instead.
    private func checkFollow() {
        guard let h = followHex, !networkPaused else { return }
        let now = Date()
        // Not heard of for a while by any answer, the radar's, the
        // network's or Sky view's: looked for.
        if !followSearching, planes[h] == nil, now.timeIntervalSince(followLastHeard(h)) > Self.followQuietS {
            followMissed()
        }
        guard followSearching, let f = followFix else { return }
        // the network turned off meanwhile: nothing is looking any more
        // A watched flight on its way is followed through any gap, however
        // long: neither limit ends it (#170). Its watch says when it is over.
        if !networkOn || DemoFeed.isOn || !followThroughGaps
            && (now.timeIntervalSince(f.searchingSince ?? now) > Self.followSearchMaxS
                || now.timeIntervalSince(f.seenAt) > Self.followMaxS) {
            endFollow()
        }
    }

    /// Kept on the phone, so a follow outlives iOS ending the app in the
    /// background. Not more than every 15 s unless something changed.
    ///
    /// Not a watched flight's (#170): where it is stays with its watch, in a
    /// folder left out of backups, and these preferences are backed up. A
    /// copy made before it was watched is removed. The watches' tracker
    /// takes such a follow up again after a relaunch (followWatched).
    func keepFollow(now: Bool = true) {
        guard !isDemo, var f = followFix, f.hex == followHex else { return }
        if followMark != nil || followTakenFromWatch {
            if UserDefaults.standard.object(forKey: Self.followKey) != nil { UserDefaults.standard.removeObject(forKey: Self.followKey) }
            return
        }
        guard now || Date().timeIntervalSince(followSavedAt) > 15 else { return }
        followSavedAt = Date()
        f.rangeNm = rangeNm
        f.centred = followCentred
        if let data = try? JSONEncoder().encode(f) { UserDefaults.standard.set(data, forKey: Self.followKey) }
    }

    /// A follow kept from before iOS ended the app, taken up again if it is
    /// recent enough: looked for round where it should be by now, at the
    /// range it was followed at.
    private func restoreFollow() {
        guard followHex == nil, !isDemo, let data = UserDefaults.standard.data(forKey: Self.followKey) else { return }
        guard var f = try? JSONDecoder().decode(FollowedFix.self, from: data),
              Date().timeIntervalSince(f.seenAt) < Self.followMaxS, networkOn else {
            UserDefaults.standard.removeObject(forKey: Self.followKey)
            return
        }
        // looked for from now: the time the app was gone is not time spent
        // looking (#147 review, 2026-12-17); seenAt still caps it at 2 h
        f.searchingSince = Date()
        followFix = f
        followSearching = true
        followHex = f.hex
        // the view as it was: on the aircraft, at its range, or off it, on
        // the radar, with the chip's recenter to go back (#147 follow-up)
        followCentred = f.centred ?? true
        if followCentred {
            setRange(f.rangeNm)
        } else {
            // Off it with no radar and no location: where the map was, which
            // is the start place, at once (#211; it was held at the aircraft,
            // there being nowhere else). Nothing has been moved since the
            // launch: a fix that comes still has the view.
            lookAround()
            personMoved = false
        }
    }

    // ---- watched flights (#164, #170) ------------------------------------------

    /// The watched flight the followed aircraft is, as the watches' tracker
    /// last marked it; nothing for an ordinary follow. Only a flight: a
    /// watched aircraft has no estimate to follow it by, and no position
    /// kept with its watch.
    var followMark: WatchMark? {
        guard let h = followHex else { return nil }
        return watchMarks.first { $0.kind == .flight && $0.hex == h }
    }
    /// The followed aircraft is a watched flight still on its way, followed
    /// through gaps in coverage (#170). One that has landed, or probably
    /// has, is followed as any other aircraft, and given up as any other
    /// once it goes quiet. So is one that is lost: it has had time to
    /// arrive and has not been heard since, and a follow asks every minute
    /// for as long as the app is on screen. So is a flight that is not a
    /// scheduled airline's: it is never searched for (the #150 review, F5).
    var followThroughGaps: Bool {
        guard let m = followMark else { return followTakenFromWatch }
        return m.scheduled && m.state != .landed && m.state != .probablyLanded && m.state != .lost
    }
    /// A follow taken up from a watch (followWatched) counts as a watched
    /// flight's for its first minute, mark or no mark: the tracker writes
    /// the marks on its next tick, and a follow taken up at launch from a
    /// report hours old was given up before that. After the minute only the
    /// mark says so.
    static let followFromWatchGraceS: TimeInterval = 60
    private var followFromWatch: (hex: String, at: Date)?
    private var followTakenFromWatch: Bool {
        guard let w = followFromWatch, w.hex == followHex else { return false }
        return Date().timeIntervalSince(w.at) < Self.followFromWatchGraceS
    }
    /// For the screen: the followed aircraft is a watched flight that is
    /// missing, and shown where it should be by now. It reads "OUT OF
    /// COVERAGE, ESTIMATED", not "LOOKING FOR" (#170).
    var followOutOfCoverage: Bool { followSearching && followThroughGaps }

    /// How old a copy a watch's question accepts, in seconds: the oldest the
    /// relay keeps one (KEEP_S in relay/src/aircraft.js), so a copy somebody
    /// else already paid for is used when there is one.
    static let watchMaxAgeS = 120

    /// One look at the area round a place, for a watched flight that is not
    /// on screen (#164): one shared disc, as wide as the widest follow
    /// search. Nothing when the network is off, in the demo, or while Sky
    /// view is asking.
    ///
    /// Always the relay, never the radar's own faster copy, which is
    /// refreshed every 15 s and would cost more. A refusal is the watches'
    /// own (`quiet: .watch`): it does not silence the map, and is not said
    /// on it. Nothing of the answer is put on screen.
    func watchLook(around at: Coordinate) async -> NetworkFeed.Look? {
        guard networkOn, !DemoFeed.isOn, !networkPaused else { return nil }
        return await NetworkFeed.fetchView(around: at, halfNm: Self.followSearchMaxHalfNm, radar: nil,
                                           maxAge: Self.watchMaxAgeS, quiet: .watch)
    }

    /// Whether the view's own question already covers `reach` nm round a
    /// place, so a watch need not ask about it: asked for the view as it is,
    /// answered whole, within the last two minutes. What it held is in
    /// `viewNetwork`, or, for an aircraft the radar hears, in `planes`.
    func viewCovers(_ at: Coordinate, reach: Double) -> Bool {
        guard wantsViewNetwork, !networkPaused, let shown = viewNetworkShown,
              Date().timeIntervalSince(viewNetworkAnsweredAt) <= Self.networkDropInterval else { return false }
        return Self.planCovers(shown, at: at, reach: reach)
    }

    /// Follow a watched flight from where it was last heard, as kept with
    /// the watch: it need not be in any answer the app has (#170). So a
    /// flight opened from the list is followed after the app was closed,
    /// and a follow of one is taken up again after a relaunch (it is not
    /// kept in preferences, keepFollow). `fix.centred` false leaves the view
    /// where it is.
    ///
    /// False when it was not taken up: its operator asked not to be tracked
    /// (#152), or it is in no answer and nothing could find it (the network
    /// off, the demo).
    @discardableResult
    func followWatched(_ fix: FollowedFix) -> Bool {
        guard !isHidden(fix.hex) else { return false }
        let centred = fix.centred ?? true
        let inHand = plane(fix.hex) != nil || (followHex == fix.hex && followFix != nil)
        guard inHand || (networkOn && !DemoFeed.isOn) else { return false }
        followFromWatch = (fix.hex, Date())
        // a copy kept before it was watched, or another follow's, does not stay
        UserDefaults.standard.removeObject(forKey: Self.followKey)
        // In an answer the app has: that report leads, as in any follow.
        // Followed already: what is known of it now is newer than the watch's.
        if inHand {
            if centred { follow(fix.hex) } else { followHex = fix.hex }
            return followHex == fix.hex
        }
        var f = fix
        // looked for from now, at the view's own zoom
        f.searchingSince = Date()
        f.rangeNm = rangeNm
        f.centred = centred
        if centred { personMoved = true }
        // before followHex: a follow whose report is already in hand keeps it (followChanged)
        followFix = f
        followSearching = true
        followHex = f.hex
        if followCentred != centred { followCentred = centred }
        return true
    }

    /// The radar has not answered for a while (the network's aircraft, when
    /// they are what the view shows, keep it from reading as "no signal").
    var isStale: Bool {
        !connecting && (!connected || Date().timeIntervalSince(lastGoodFetch) > staleInterval)
    }
    /// Nothing at all under the view.
    var isEmptyView: Bool { isStale && viewNetwork.isEmpty }
}
