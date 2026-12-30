import SwiftUI

enum LabelSide { case left, right }

/// Mutable per-plane render state — the Swift equivalent of the JS `planes`
/// Map's value objects. A reference type so RadarViewModel/RadarView can
/// update fields in place every frame without rebuilding the whole
/// dictionary (matches the mutation-in-place pattern the web version uses).
final class PlaneState: Identifiable {
    let hex: String
    var id: String { hex }

    var cs: String = ""
    var bearing: Double = 0
    var range: Double = 0
    var targetBearing: Double = 0
    var targetRange: Double = 0
    var alt: Altitude = .unknown
    var hdg: Double = 0
    var realHdg: Double?
    var speed: Double?
    var lat: Double?
    var lon: Double?
    /// Where the blip is drawn: eased toward the last report, so it glides
    /// between reports instead of jumping (roadmap 2.23: positions are kept
    /// as lat/lon, not as bearing and range from the radar, so a view panned
    /// to another city draws its aircraft on the right streets).
    var dispLat: Double?
    var dispLon: Double?
    /// When the reported position last changed: the blip is carried forward
    /// from it along `hdg` at `speed` (RadarView.drMaxS at most), so it keeps
    /// moving between polls -- every 4 s away from home (#67) -- as the
    /// kiosk's aircraft do between their own reports.
    var fixAt: Date?
    /// How far from `fixAt` it may be carried, when that isn't the usual
    /// (RadarView.drMaxS): the network's aircraft come every 15 s or more,
    /// not every second or four (2026-12-11), so they are carried until the
    /// next answer is in, and carryMaxS at most.
    var carryS: Double?
    /// How often the network is asked round a view, unless the caller says
    /// otherwise, and how often the radar asks for its own ring.
    static let networkEveryS = 15.0
    static let ringEveryS = 60.0
    /// What an answer may take to arrive once it is due.
    static let networkLateS = 5.0
    /// A report older than this is carried no further, as on the kiosk
    /// (GHOST_DR_MAX_S in index.html).
    static let carryMaxS = 120.0
    /// What the last report moved the estimate by, let out over the next
    /// second or so, so Sky view's label glides there instead of jumping.
    private var jump: (lat: Double, lon: Double, at: Date)?
    var airlineIcao: String?
    var airlineLabel: String = AirlineTable.privateLabel
    var badgeColor: Color = AirlineTable.privateColor
    /// Whether the badge is a real airline's, not the private-aircraft or a
    /// military label: the color key's badge row counts only these (#222).
    var hasAirlineBadge = false
    var typeLabel: String?
    /// What its picture is chosen by when there is no photo of it (#216):
    /// the ICAO type code (from the core feed, the radar's type database or
    /// the network's "t"), its Doc 8643 description and wake class (from the
    /// radar only), the ADS-B category, and a military address.
    var typeCode: String?
    var typeDesc: String?
    var wtc: String?
    var category: String?
    var isMilitary = false
    /// The outline drawn when there is no photo of it or of its type.
    var kind: AircraftKind {
        if let typeCode, let k = AircraftArt.shared.marks.kinds[typeCode] { return k }
        return aircraftKind(desc: typeDesc, wtc: wtc, category: category, typeCode: typeCode, military: isMilitary)
    }
    /// The kind its mark on the map is drawn as. The map draws every aircraft
    /// many times a second: worked out again only when what it is made from
    /// has changed.
    var markKind: AircraftKind {
        let from = [typeCode, typeDesc, wtc, category, airlineIcao, isMilitary ? "mil" : nil]
        if let marked, marked.from == from { return marked.kind }
        let k = AircraftArt.shared.markKind(kind, typeCode: typeCode, airline: airlineIcao.flatMap { AirlineTable.byICAO[$0] == nil ? nil : $0 })
        marked = (from, k)
        return k
    }
    private var marked: (from: [String?], kind: AircraftKind)?
    var lastSeen: Date = Date()
    /// Reported by a public network, not heard by this radar (roadmap 2.8).
    var isNetwork = false
    /// From the network around the view's center (roadmap 2.23), rather than
    /// from the radar's own feed.
    var fromView = false
    /// Route, registration and owner as the core feed has them, if it does.
    var feedRoute: FeedRoute?
    var reg: String?
    var owner: FeedOwner?
    /// The rest of what the kiosk shows for an aircraft (#77).
    var squawk: String?
    var vrate: Double?
    var band: String?
    var rare: FeedRare?
    var sightings: FeedSightings?
    /// Its listing's category, for the group on the details' Notable row
    /// from a radar older than the groups (#155).
    var notable: FeedNotable?
    /// The aircraft database's flags, from the radar or, for the network's
    /// aircraft, the relay. Nil until an answer carries them (a radar older
    /// than the flags never does). WatchRules.isHidden reads them: an
    /// aircraft whose operator asked not to be tracked is drawn and counted
    /// like any other, and never followed or watched (#152).
    var dbFlags: Int?
    /// True when the core feed labeled this aircraft, so the app needn't.
    var fromFeed = false

    /// Where it has been: its reported positions, for the trail on the radar
    /// (#58) and Sky view's tracks across the sky (#40). Kept on the phone,
    /// from the moment the app opened. A point is a REPORTED position, never
    /// where the blip was drawn, so a correction moves the blip and not the
    /// trail (as on the kiosk since 2026-10-04).
    struct Fix { let lat: Double; let lon: Double; let altFt: Double; let at: Date }
    private(set) var history: [Fix] = []
    static let historySeconds: TimeInterval = 15 * 60
    static let historyPoints = 900

    var coordinate: Coordinate? {
        guard let lat, let lon else { return nil }
        return Coordinate(lat: lat, lon: lon)
    }
    var displayCoordinate: Coordinate? {
        guard let dispLat, let dispLon else { return coordinate }
        return Coordinate(lat: dispLat, lon: dispLon)
    }

    /// Where it is now by its last report, speed and track, for Sky view; the
    /// radar eases its own blips along (RadarView.drawPlanes). In the sky
    /// only a reported heading will do: without one it stays put.
    func estimated(at now: Date) -> Coordinate? {
        guard let c = carried(to: now) else { return nil }
        guard let j = jump else { return c }
        let left = exp(-max(0, now.timeIntervalSince(j.at)) / 0.5)
        return Coordinate(lat: c.lat + j.lat * left, lon: c.lon + j.lon * left)
    }

    private func carried(to now: Date) -> Coordinate? {
        guard let lat, let lon else { return nil }
        let age = min(carryS ?? RadarView.drMaxS, max(0, now.timeIntervalSince(fixAt ?? lastSeen)))
        guard let gs = speed, gs > 30, !alt.isGround, realHdg != nil else { return Coordinate(lat: lat, lon: lon) }
        let nm = gs * age / 3600, t = hdg * .pi / 180
        return Coordinate(lat: lat + nm * cos(t) / 60,
                          lon: lon + nm * sin(t) / (60 * max(0.2, cos(lat * .pi / 180))))
    }

    // Screen-space layout state, recomputed every frame by RadarView.
    var anchorX: CGFloat = 0
    var anchorY: CGFloat = 0
    var color: Color = .gray
    var labelX: CGFloat?
    var labelY: CGFloat?
    var labelW: CGFloat = 0
    var labelH: CGFloat = 0
    var labelSide: LabelSide = .right
    /// The tag's chosen slot (#122): how far above (-) or below (+) the
    /// blip's level it sits, on `labelSide`. Kept from frame to frame and
    /// changed only when it stops fitting, so a crowd holds still.
    var labelSlot: CGFloat?
    /// Where the tag is drawn, from its blip, easing toward the slot: the
    /// tag rides with its blip and glides when its slot changes.
    var labelOffX: CGFloat?
    var labelOffY: CGFloat?
    /// The room a tag keeps, grown at once and shrunk only by a lot (#122):
    /// a speed going from 99 to 100 kt and back must not push a neighbor
    /// out and let it back in at every poll.
    var labelRoom: CGSize?
    /// Off the screen or unlabeled: it starts afresh when it is back.
    func clearLabel() { labelX = nil; labelY = nil; labelSlot = nil; labelOffX = nil; labelOffY = nil; labelRoom = nil }

    /// Where it was before this phone saw it, from the radar's own trail
    /// (#84): fixes older than the first one here go in front, within
    /// historySeconds, so the trail starts where the radar's does.
    func seedHistory(_ older: [Fix]) {
        let now = Date()
        let first = history.first?.at ?? now
        let add = older.filter { $0.at < first && now.timeIntervalSince($0.at) <= Self.historySeconds }
        guard !add.isEmpty else { return }
        history = add + history
        if history.count > Self.historyPoints { history.removeFirst(history.count - Self.historyPoints) }
    }

    init(hex: String, from n: NormalizedAircraft, reportedAt: Date? = nil, every: Double? = nil) {
        self.hex = hex
        apply(n, reportedAt: reportedAt, every: every)
        bearing = n.bearing
        range = n.range
        targetBearing = n.bearing
        targetRange = n.range
        dispLat = n.lat
        dispLon = n.lon
    }

    /// `reportedAt` is when it was there, for an aircraft from the network's
    /// own answer, which can be many seconds old. Its blip is carried on
    /// from that moment, not from when the answer came, or every answer
    /// would pull it back. The network's aircraft in the radar's own feed say
    /// their age themselves: up to two minutes (2026-12-11). `every` is how
    /// many seconds apart the network's answers come.
    func apply(_ n: NormalizedAircraft, reportedAt given: Date? = nil, every: Double? = nil) {
        let now = Date()
        let was = estimated(at: now)
        let inRing = n.raw.isNetwork
        let reportedAt = given ?? (inRing ? n.raw.seenPos.map { now.addingTimeInterval(-max(0, $0)) } : nil)
        // The relay's discs, and the radar's, are of different ages: an
        // older report than the one in hand doesn't move it.
        let older = reportedAt.map { at in fixAt.map { at < $0.addingTimeInterval(-2) } ?? false } ?? false
        if !older { applyReport(n, reportedAt: reportedAt, now: now) }
        isNetwork = inRing || reportedAt != nil
        carryS = isNetwork
            ? min(Self.carryMaxS, max(0, now.timeIntervalSince(fixAt ?? now)) + (every ?? (inRing ? Self.ringEveryS : Self.networkEveryS)) + Self.networkLateS)
            : nil
        if !older || n.raw.feedOperator != nil { applyLabels(n) }
        // Whatever the report's age: once an answer says it is hidden it
        // stays so until an answer says otherwise.
        if let flags = n.raw.dbFlags { dbFlags = flags }
        lastSeen = now
        jump = nil
        if let was, let c = carried(to: now), abs(was.lat - c.lat) < 1, abs(was.lon - c.lon) < 1 {
            jump = (was.lat - c.lat, was.lon - c.lon, now)
        }
    }

    /// Where it was and what it was doing.
    private func applyReport(_ n: NormalizedAircraft, reportedAt: Date?, now: Date) {
        targetBearing = n.bearing
        targetRange = n.range
        alt = n.alt
        hdg = n.hdg
        realHdg = n.realHdg
        speed = n.speed
        lat = n.lat
        lon = n.lon
        if dispLat == nil { dispLat = n.lat; dispLon = n.lon }
        if let la = n.lat, let lo = n.lon {
            if history.last.map({ $0.lat != la || $0.lon != lo }) ?? true {
                let ft: Double = n.alt == .ground ? 0 : (n.alt.feetValue ?? history.last?.altFt ?? 0)
                history.append(Fix(lat: la, lon: lo, altFt: ft, at: reportedAt ?? now))
                fixAt = now
                if let reportedAt, reportedAt < now { fixAt = reportedAt }
            }
            if let keep = history.firstIndex(where: { now.timeIntervalSince($0.at) <= Self.historySeconds }), keep > 0 {
                history.removeFirst(keep)
            }
            if history.count > Self.historyPoints { history.removeFirst(history.count - Self.historyPoints) }
        }
        squawk = n.raw.squawk
        vrate = n.raw.vrate
    }

    /// Who it is.
    private func applyLabels(_ n: NormalizedAircraft) {
        cs = n.cs
        airlineIcao = n.airlineIcao
        fromFeed = n.raw.feedOperator != nil
        feedRoute = n.raw.feedRoute
        if let r = n.raw.reg { reg = r }
        owner = n.raw.owner
        band = n.raw.band
        rare = n.raw.rare
        notable = n.raw.notable
        if let s = n.raw.sightings { sightings = s }
        if let name = n.raw.feedType?.name ?? n.raw.feedType?.code { typeLabel = name }
        if let code = AircraftArt.typeCode(n.raw.feedType?.code) { typeCode = code }
        if let d = n.raw.feedType?.desc, d.count == 3 { typeDesc = d }
        if let w = n.raw.feedType?.wtc, !w.isEmpty { wtc = w }
        if let c = n.raw.category { category = c }
        isMilitary = n.military != nil
        if let op = n.raw.feedOperator {
            // The radar's own label (deploy/labels.py): the same rules as below,
            // but one copy, shared with the kiosk and the alerts.
            airlineLabel = op.label
            badgeColor = Color(hex: op.color)
            hasAirlineBadge = op.kind == "airline"
        } else if let military = n.military {
            airlineLabel = military
            badgeColor = AirlineTable.militaryColor
            hasAirlineBadge = false
        } else {
            airlineLabel = n.airline?.name ?? (n.airlineIcao == nil ? AirlineTable.privateLabel : AirlineTable.otherLabel)
            badgeColor = n.airline?.color ?? AirlineTable.privateColor
            hasAirlineBadge = n.airline != nil
        }
    }

    /// The chosen theme's altitude color (see Palette).
    static func altColor(_ alt: Altitude) -> Color { Palette.current.altColor(alt) }

    /// Altitude as the kiosk writes it (formatAltitude in index.html, #77).
    static func altLabel(_ alt: Altitude) -> String {
        switch alt {
        case .ground: return "On ground"
        case .unknown: return "—"
        case .feet(let ft): return "\(Int(ft).formatted()) ft"
        }
    }
}
