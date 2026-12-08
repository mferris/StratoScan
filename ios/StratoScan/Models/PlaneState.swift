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
    var airlineIcao: String?
    var airlineLabel: String = AirlineTable.privateLabel
    var badgeColor: Color = AirlineTable.privateColor
    var typeLabel: String?
    var lastSeen: Date = Date()
    /// Reported by a public network, not heard by this radar (roadmap 2.8).
    var isNetwork = false
    /// From the network around the view's centre (roadmap 2.23), rather than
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
    /// True when the core feed labelled this aircraft, so the app needn't.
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
    /// a speed going from 99 to 100 kt and back must not push a neighbour
    /// out and let it back in at every poll.
    var labelRoom: CGSize?
    /// Off the screen or unlabelled: it starts afresh when it is back.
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

    init(hex: String, from n: NormalizedAircraft) {
        self.hex = hex
        apply(n)
        bearing = n.bearing
        range = n.range
        targetBearing = n.bearing
        targetRange = n.range
        dispLat = n.lat
        dispLon = n.lon
    }

    func apply(_ n: NormalizedAircraft) {
        targetBearing = n.bearing
        targetRange = n.range
        cs = n.cs
        alt = n.alt
        hdg = n.hdg
        realHdg = n.realHdg
        speed = n.speed
        lat = n.lat
        lon = n.lon
        if dispLat == nil { dispLat = n.lat; dispLon = n.lon }
        if let la = n.lat, let lo = n.lon {
            let now = Date()
            if history.last.map({ $0.lat != la || $0.lon != lo }) ?? true {
                let ft: Double = n.alt == .ground ? 0 : (n.alt.feetValue ?? history.last?.altFt ?? 0)
                history.append(Fix(lat: la, lon: lo, altFt: ft, at: now))
                fixAt = now
            }
            if let keep = history.firstIndex(where: { now.timeIntervalSince($0.at) <= Self.historySeconds }), keep > 0 {
                history.removeFirst(keep)
            }
            if history.count > Self.historyPoints { history.removeFirst(history.count - Self.historyPoints) }
        }
        airlineIcao = n.airlineIcao
        isNetwork = n.raw.isNetwork
        fromFeed = n.raw.feedOperator != nil
        feedRoute = n.raw.feedRoute
        if let r = n.raw.reg { reg = r }
        owner = n.raw.owner
        squawk = n.raw.squawk
        vrate = n.raw.vrate
        band = n.raw.band
        rare = n.raw.rare
        if let s = n.raw.sightings { sightings = s }
        if let name = n.raw.feedType?.name ?? n.raw.feedType?.code { typeLabel = name }
        if let op = n.raw.feedOperator {
            // The radar's own label (deploy/labels.py): the same rules as below,
            // but one copy, shared with the kiosk and the alerts.
            airlineLabel = op.label
            badgeColor = Color(hex: op.color)
        } else if let military = n.military {
            airlineLabel = military
            badgeColor = AirlineTable.militaryColor
        } else {
            airlineLabel = n.airline?.name ?? AirlineTable.privateLabel
            badgeColor = n.airline?.color ?? AirlineTable.privateColor
        }
        lastSeen = Date()
    }

    /// The chosen theme's altitude colour (see Palette).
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
