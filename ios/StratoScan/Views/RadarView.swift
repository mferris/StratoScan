import SwiftUI

/// The whole radar — rings, sweep, trails, aircraft blips, and collision-
/// avoiding labels with leader lines — drawn as one Canvas every frame.
/// Unlike the web version (Canvas for blips/rings, separate DOM divs for
/// labels, because HTML canvas can't measure DOM text), SwiftUI's
/// GraphicsContext can both measure and draw text, so everything lives in a
/// single Canvas here — simpler than the two-layer split the browser needed.
///
/// The picture fills the screen (roadmap 2.22): the map is under all of it,
/// the radar's 20 nm ring is a line on the map, and the view can be panned
/// and zoomed anywhere (2.23). Positions are projected from each aircraft's
/// latitude and longitude onto the view's own flat map (Geo.localOffset), so
/// a view over another city is right there too.
struct RadarView: View {
    @ObservedObject var viewModel: RadarViewModel
    @ObservedObject var santa: SantaRide
    /// Text and symbols, scaled up on an iPad's bigger screen (#39); 1 on a phone.
    var uiScale: CGFloat = 1
    /// The screen's own controls and words, in this view's coordinates:
    /// tags keep out of them (#121), as they do the screen's edges.
    var keepOut: [CGRect] = []
    /// The screen's safe area: the followed aircraft's pointer keeps inside
    /// it, off the Dynamic Island and the home indicator (#147 follow-up).
    var safeArea = EdgeInsets()
    /// The followed aircraft's mark pulses gently, unless Reduce Motion is on.
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    private let rangeRings = 4
    /// What the fingers measure from, nil until there is a map to move (#211).
    @State private var pinchStart: RadarViewModel.PinchStart?
    @State private var dragStart: RadarViewModel.DragStart?
    /// The pinch and the drag of one touch, kept apart (PinchDragGate).
    @State private var gate = PinchDragGate()
    private let sweepSpeed: Double = 0.008 * 60 // radians/sec (web version: 0.008/frame @ ~60fps)
    private let smoothTau = 0.35
    /// How far ahead of its last reported position a blip may be carried
    /// (seconds of its own speed and track): two of the away poll's 4 s, so a
    /// missed poll still moves smoothly, and no further, so a turn is not
    /// drawn as a straight line for long. The network's aircraft come less
    /// often and have a longer reach of their own (PlaneState.carryS).
    static let drMaxS: Double = 10
    /// Clear of the largest mark, a wide-body's.
    private var labelGap: CGFloat { 17 * uiScale }
    private let labelMargin: CGFloat = 4
    private let labelSpringTau = 0.22
    /// A tag looks this many slots up and down for room (#122), each half
    /// its height apart, before it gives up and stays where it was.
    private let labelSlotSteps = 4
    /// A tag keeps its slot while it overlaps another by no more than this,
    /// and takes a new one only with labelMargin clear: the gap between the
    /// two is what stops a tag flicking between slots as the blips drift.
    private let labelKeepOverlap: CGFloat = 2
    /// Trails (#58): older segments dim toward the floor rather than vanish,
    /// as on the kiosk, so a long path stays visible end to end.
    private let trailFade: TimeInterval = 5 * 60
    private let trailFloor = 0.25

    // The chosen theme's colors (Palette), read as each frame is drawn.
    private var pal: Palette { Palette.current }
    private var colorRing: Color { pal.ring }
    private var colorRingBright: Color { pal.ringBright }
    private var colorSweep: Color { pal.sweep }
    private var colorTextDim: Color { pal.textDim }
    private var colorLow: Color { pal.low }

    /// The view's radius in points: the range (`rangeNm`) reaches the nearer
    /// edge of the screen, a little inside it.
    static func radius(_ size: CGSize) -> CGFloat { min(size.width, size.height) / 2 - 12 }

    var body: some View {
        GeometryReader { geo in
            TimelineView(.animation) { timeline in
                Canvas { context, canvasSize in
                    render(context: &context, canvasSize: canvasSize, now: timeline.date, origin: geo.frame(in: .global).origin)
                }
                // The canvas is one picture to VoiceOver: each watched flight
                // and aircraft on it is read out, with the word "estimated"
                // when its place is worked out and not heard (#161).
                .accessibilityChildren {
                    ForEach(spokenMarks, id: \.id) { m in
                        Text(m.words).accessibilityLabel(m.words)
                    }
                }
            }
            .drawingGroup()
            .contentShape(Rectangle())
            // Double-tap zooms in a step on the spot tapped; a single tap picks
            // an aircraft; a pinch zooms from a continent down to about a
            // mile, keeping the spot under the fingers where it is; a drag
            // moves the view anywhere (roadmap 2.9, 2.23).
            .gesture(SpatialTapGesture(count: 2).onEnded { tap in
                gate.touchEnded()
                viewModel.zoom(to: viewModel.rangeNm / 2, anchor: anchor(tap.location, geo.size),
                               from: (viewModel.rangeNm, viewModel.viewCentre))
            }.exclusively(before: SpatialTapGesture().onEnded { tap in
                gate.touchEnded()
                // the pointer toward the followed aircraft, off the screen:
                // the view back on it (#147 follow-up review, 2026-12-17)
                if let r = viewModel.followPointerRect, r.insetBy(dx: -8, dy: -8).contains(tap.location) {
                    viewModel.recentreOnFollow()
                    return
                }
                if santa.rect?.contains(tap.location) == true, viewModel.plane(at: tap.location) == nil { santa.ride(viewModel); return }
                viewModel.selectedHex = viewModel.plane(at: tap.location)?.hex
            }))
            .simultaneousGesture(MagnifyGesture()
                .onChanged { value in
                    if pinchStart == nil {
                        // A drag that got going just before the pinch was
                        // the pinch's own fingers: a view kept on the
                        // followed aircraft goes back on it, and the pinch
                        // zooms round it (#147 follow-up review, 2026-12-17).
                        if gate.pinchBegan(dragFromCentred: dragStart?.centred), !viewModel.followCentred {
                            viewModel.recentreOnFollow()
                        }
                    }
                    viewModel.pinch(&pinchStart, to: Double(value.magnification), anchor: anchor(value.startLocation, geo.size))
                }
                .onEnded { _ in pinchStart = nil; gate.pinchEnded(at: Date()) })
            .simultaneousGesture(DragGesture(minimumDistance: 10)
                .onChanged { value in
                    // A pinch moves both fingers; the pinch decides. A touch
                    // that has pinched moves the view no more until every
                    // finger is up: the finger left down after the other
                    // lifted moved it a little, and took the view off a
                    // followed aircraft (#147 follow-up review, 2026-12-17).
                    guard gate.dragMayPan(pinching: pinchStart != nil,
                                          travel: hypot(value.translation.width, value.translation.height),
                                          at: Date()) else { dragStart = nil; return }
                    santa.leave(viewModel)
                    viewModel.drag(&dragStart, to: value.translation, radius: Double(Self.radius(geo.size)))
                }
                .onEnded { _ in dragStart = nil; gate.touchEnded() })
        }
    }

    /// A point on screen as a fraction of the view's radius from its middle.
    /// Riding with Santa, its middle: a zoom goes round him.
    private func anchor(_ p: CGPoint, _ size: CGSize) -> CGPoint {
        if santa.riding { return .zero }
        let r = Self.radius(size)
        return CGPoint(x: (p.x - size.width / 2) / r, y: (p.y - size.height / 2) / r)
    }

    private func render(context: inout GraphicsContext, canvasSize: CGSize, now: Date, origin: CGPoint) {
        let cx = canvasSize.width / 2
        let cy = canvasSize.height / 2
        let r = Self.radius(canvasSize)

        let dt: Double
        if let last = viewModel.lastFrameTime {
            dt = min(0.25, max(0, now.timeIntervalSince(last)))
        } else {
            dt = 0
        }
        viewModel.lastFrameTime = now

        // Rings, crosshair and sweep belong to the ground, not the screen: they
        // center on the radar and mark real distances from it, so zooming and
        // panning carry them along with the map.
        let k = r / CGFloat(viewModel.rangeNm)          // points per nm
        if let ro = viewModel.radarOffset {
            let radar = CGPoint(x: cx + CGFloat(ro.east) * k, y: cy - CGFloat(ro.north) * k)
            drawRings(&context, radar: radar, k: k, canvasSize: canvasSize)
            drawSweep(&context, radar: radar, k: k)
        }
        drawCompass(&context, canvasSize: canvasSize)
        let walls = keepOut.map { $0.offsetBy(dx: -origin.x, dy: -origin.y) }
        drawPlanes(&context, cx: cx, cy: cy, k: k, canvasSize: canvasSize, dt: dt, now: now, walls: walls)

        viewModel.sweepAngle += sweepSpeed * dt
        if viewModel.sweepAngle > .pi * 2 { viewModel.sweepAngle -= .pi * 2 }
    }

    // MARK: - Rings

    private func drawRings(_ context: inout GraphicsContext, radar: CGPoint, k: CGFloat, canvasSize: CGSize) {
        let ring = CGFloat(viewModel.ringNm)
        let step = ring / CGFloat(rangeRings)                 // 5 nm
        var rings: [(nm: CGFloat, major: Bool)] = (1...rangeRings).map { (step * CGFloat($0), true) }
        // Close in, the 5 nm rings are off the screen: add one every nanomile
        // so there is always a distance to read.
        if viewModel.rangeNm <= 6 {
            rings += stride(from: 1, to: ring, by: 1).filter { $0.truncatingRemainder(dividingBy: step) != 0 }.map { (CGFloat($0), false) }
        }
        let cx = canvasSize.width / 2, cy = canvasSize.height / 2
        let reach = hypot(canvasSize.width, canvasSize.height) / 2     // the screen's corner
        // brighter than the rings: zoomed in they sit over busy streets
        let labelColor = pal.ringLabel
        for (nm, major) in rings {
            let ringR = nm * k
            // skip rings wholly off the screen, or so small they're noise
            let d = hypot(radar.x - cx, radar.y - cy)
            if d - ringR > reach || ringR - d > reach || ringR < 6 { continue }
            var path = Path()
            path.addEllipse(in: CGRect(x: radar.x - ringR, y: radar.y - ringR, width: ringR * 2, height: ringR * 2))
            context.stroke(path, with: .color(nm == ring ? colorRingBright : colorRing.opacity(major ? 1 : 0.55)),
                           lineWidth: nm == ring ? 1.5 : 1)
            // The label sits where the ring crosses the line from the radar
            // toward the middle of the view, so it is on screen whenever the
            // ring is; straight north of the radar when they coincide.
            let toward = d > 1 ? CGPoint(x: (cx - radar.x) / d, y: (cy - radar.y) / d) : CGPoint(x: 0, y: -1)
            let at = CGPoint(x: radar.x + toward.x * ringR + 6, y: radar.y + toward.y * ringR + 4)
            // no label on a ring too small to read one against (zoomed far out)
            if ringR >= 24 && at.x > 4 && at.x < canvasSize.width - 30 && at.y > 4 && at.y < canvasSize.height - 16 {
                context.draw(Text("\(Int(nm))nm").font(.system(size: 10 * uiScale, weight: .medium, design: .monospaced)).foregroundColor(labelColor),
                             at: at, anchor: .topLeading)
            }
        }

        // the crosshair: north-south and east-west through the radar, out to its ring
        let arm = ring * k
        var cross = Path()
        cross.move(to: CGPoint(x: radar.x, y: radar.y - arm)); cross.addLine(to: CGPoint(x: radar.x, y: radar.y + arm))
        cross.move(to: CGPoint(x: radar.x - arm, y: radar.y)); cross.addLine(to: CGPoint(x: radar.x + arm, y: radar.y))
        context.stroke(cross, with: .color(pal.crosshair), lineWidth: 1)

        var dot = Path()
        dot.addEllipse(in: CGRect(x: radar.x - 3, y: radar.y - 3, width: 6, height: 6))
        context.fill(dot, with: .color(colorSweep))
    }

    /// N, S, E, W stay at the edges of the screen: they say which way is
    /// which, not where anything is.
    private func drawCompass(_ context: inout GraphicsContext, canvasSize: CGSize) {
        let compassColor = pal.compass
        let compassFont = Font.system(size: 13 * uiScale, weight: .semibold)
        let w = canvasSize.width, h = canvasSize.height
        context.draw(Text("N").font(compassFont).foregroundColor(compassColor), at: CGPoint(x: w / 2, y: 14), anchor: .center)
        context.draw(Text("S").font(compassFont).foregroundColor(compassColor), at: CGPoint(x: w / 2, y: h - 14), anchor: .center)
        context.draw(Text("E").font(compassFont).foregroundColor(compassColor), at: CGPoint(x: w - 12, y: h / 2), anchor: .center)
        context.draw(Text("W").font(compassFont).foregroundColor(compassColor), at: CGPoint(x: 12, y: h / 2), anchor: .center)
    }

    // MARK: - Sweep

    /// The sweep turns about the radar, out to its 20 nm ring.
    private func drawSweep(_ context: inout GraphicsContext, radar: CGPoint, k: CGFloat) {
        let angle = viewModel.sweepAngle
        let r = CGFloat(viewModel.ringNm) * k
        let cx = radar.x, cy = radar.y
        var wedge = Path()
        wedge.addEllipse(in: CGRect(x: cx - r, y: cy - r, width: r * 2, height: r * 2))
        let gradient = Gradient(stops: [
            .init(color: colorSweep.opacity(0.35), location: 0),
            .init(color: colorSweep.opacity(0), location: 0.06),
            .init(color: colorSweep.opacity(0), location: 1),
        ])
        context.fill(wedge, with: .conicGradient(gradient, center: CGPoint(x: cx, y: cy), angle: .radians(angle - .pi / 2)))

        let lineEnd = CGPoint(x: cx + r * cos(angle), y: cy + r * sin(angle))
        var line = Path()
        line.move(to: CGPoint(x: cx, y: cy))
        line.addLine(to: lineEnd)
        context.drawLayer { ctx in
            ctx.addFilter(.shadow(color: colorSweep, radius: 4))
            ctx.stroke(line, with: .color(colorSweep), lineWidth: 2)
        }
    }

    // MARK: - Planes, trails, labels, leader lines

    /// A ground position on the screen, on the view's flat map.
    private func point(_ c: Coordinate, cx: CGFloat, cy: CGFloat, k: CGFloat) -> CGPoint {
        let o = Geo.localOffset(of: c, from: viewModel.viewCentre)
        return CGPoint(x: cx + CGFloat(o.east) * k, y: cy - CGFloat(o.north) * k)
    }

    private func drawPlanes(_ context: inout GraphicsContext, cx: CGFloat, cy: CGFloat, k: CGFloat, canvasSize: CGSize, dt: Double, now: Date, walls: [CGRect]) {
        let alpha = 1 - exp(-dt / smoothTau)
        let springAlpha = 1 - exp(-dt / labelSpringTau)
        let margin: CGFloat = 80
        let onScreen = CGRect(x: -margin, y: -margin, width: canvasSize.width + 2 * margin, height: canvasSize.height + 2 * margin)

        // What is watched (#161): one mark for each, read once a frame.
        // A flight that has landed, or probably has, is over: only the trail
        // kept of it is drawn. Its aircraft flies on under the same address
        // as another flight, and is no longer the watched one.
        let all = viewModel.watchMarks
        let marks = WatchMapShape.live(all)
        let watched = Set(marks.compactMap(\.hex))
        var watchedPlanes: [String: PlaneState] = [:]

        // pass 1: motion, then where each is on the screen
        var inView: [PlaneState] = []
        let only = viewModel.onlyShown      // the others hidden (#232): moved, not drawn
        for p in viewModel.allPlanes {
            p.bearing += Geo.bearingDelta(from: p.bearing, to: p.targetBearing) * alpha
            p.range += (p.targetRange - p.range) * alpha
            if !isLookedFor(p), let e = watchEstimate(p) {
                // A watched aircraft not heard for a while (#165): drawn
                // where the watch works out it is, eased there as that moves.
                p.dispLat = (p.dispLat ?? e.lat) + (e.lat - (p.dispLat ?? e.lat)) * alpha
                p.dispLon = (p.dispLon ?? e.lon) + (e.lon - (p.dispLon ?? e.lon)) * alpha
            } else if isEstimate(p), let e = viewModel.followEstimate(at: now) {
                // The followed aircraft, missing: drawn where it should be by
                // now, which is the middle of the view (#147, 2026-12-17).
                p.dispLat = e.lat
                p.dispLon = e.lon
            } else if var la = p.lat, var lo = p.lon {
                // Carried forward from the last reported position at its
                // reported speed and track, then eased toward that.
                if let at = p.fixAt, let kt = p.speed, kt >= 40, !p.alt.isGround, p.realHdg != nil {
                    let age = min(p.carryS ?? Self.drMaxS, max(0, now.timeIntervalSince(at)))
                    let nm = kt * age / 3600
                    let rad = p.hdg * .pi / 180
                    la += nm / 60 * cos(rad)
                    lo += nm / 60 * sin(rad) / max(0.2, cos(la * .pi / 180))
                }
                p.dispLat = (p.dispLat ?? la) + (la - (p.dispLat ?? la)) * alpha
                p.dispLon = (p.dispLon ?? lo) + (lo - (p.dispLon ?? lo)) * alpha
            }
            p.color = PlaneState.altColor(p.alt)
            guard let c = p.displayCoordinate else { p.clearLabel(); continue }
            let at = point(c, cx: cx, cy: cy, k: k)
            p.anchorX = at.x
            p.anchorY = at.y
            if watched.contains(p.hex), watchedPlanes[p.hex] == nil { watchedPlanes[p.hex] = p }
            if onScreen.contains(at), only?.contains(p.hex) ?? true { inView.append(p) } else { p.clearLabel() }
        }

        // Thousands on the screen (a wide view tiled from the network): the
        // network's aircraft become plain dots, no trail, no glow. Each glow
        // is its own layer with a blur; a few thousand of them a frame made
        // a command buffer the simulator's Metal driver could not even hand
        // over (it crashed, 2026-10-08), and a phone would not thank us
        // either. The radar's own aircraft, a few dozen at most, keep theirs.
        let dense = inView.count > Self.denseFrom
        // trails under everything else, then the blips
        // Each mark's place on the screen: its blip's when the app has the
        // aircraft, else the follow's estimate for the followed one (so its
        // rings and its blip are one place), else the mark's own position.
        let spots: [WatchSpot] = marks.compactMap { m in
            if let h = m.hex, let p = watchedPlanes[h], let c = p.displayCoordinate {
                return WatchSpot(mark: m, plane: p, coordinate: c, at: CGPoint(x: p.anchorX, y: p.anchorY))
            }
            let estimate = m.hex != nil && m.hex == viewModel.followHex ? viewModel.followEstimate(at: now) : nil
            guard let c = estimate ?? m.position.flatMap({ $0.count == 2 ? Coordinate(lat: $0[0], lon: $0[1]) : nil }) else { return nil }
            return WatchSpot(mark: m, plane: nil, coordinate: c, at: point(c, cx: cx, cy: cy, k: k))
        }
        // a watched flight's own trail stands in for its 15-minute one (#171)
        let ownTrail = Set(spots.filter { $0.mark.kind == .flight && !$0.mark.trail.isEmpty }.compactMap(\.mark.hex))
        for p in inView where !(dense && p.isNetwork) && !ownTrail.contains(p.hex) { drawTrail(&context, p: p, cx: cx, cy: cy, k: k, now: now) }
        for m in all where WatchMapShape.ended(m) { drawWatchTrail(&context, m, cx: cx, cy: cy, k: k, canvasSize: canvasSize) }
        for s in spots { drawWatchLines(&context, s, cx: cx, cy: cy, k: k, canvasSize: canvasSize) }
        // the followed aircraft over all the others (#147 follow-up)
        let followed = inView.first { $0.hex == viewModel.followHex }
        for p in inView where p !== followed { drawBlip(&context, p: p, dense: dense) }
        // The followed aircraft's own mark, whatever is tapped (#147
        // follow-up, 2026-12-17): it was only the tapped ring, which went
        // with the details. Missing, a dashed one at where it should be by
        // now, with or without its blip (none after a relaunch until it is
        // found); off the screen, a pointer at the edge.
        drawFollowMark(&context, cx: cx, cy: cy, k: k, canvasSize: canvasSize, now: now, walls: walls)
        if let followed { drawBlip(&context, p: followed, dense: dense) }
        // What is watched (#161): a ring and a badge on each, and a blip and
        // tag of its own for one the app has no aircraft for. Those tags are
        // walls to the other tags.
        var watchTags: [CGRect] = []
        for s in spots where onScreen.contains(s.at) {
            if let tag = drawWatchMark(&context, s, canvasSize: canvasSize) { watchTags.append(tag) }
        }

        if let f = santa.fix {
            drawSanta(&context, f, now: now, still: reduceMotion, onScreen: onScreen) { point($0, cx: cx, cy: cy, k: k) }
        }
        // This phone, when the owner has asked to be shown.
        if let m = viewModel.meOffset {
            let mx = cx + CGFloat(m.east) * k
            let my = cy - CGFloat(m.north) * k
            if onScreen.contains(CGPoint(x: mx, y: my)) {
                let dot = Path(ellipseIn: CGRect(x: mx - 6, y: my - 6, width: 12, height: 12))
                context.fill(dot, with: .color(Color(hex: "#3b82f6")))
                context.stroke(dot, with: .color(.white), lineWidth: 2)
                context.draw(Text("YOU").font(.system(size: 9 * uiScale, weight: .bold, design: .monospaced))
                                .foregroundColor(Color(hex: "#93c5fd")),
                             at: CGPoint(x: mx, y: my + 14), anchor: .top)
            }
        }
        // When the view is centered elsewhere, mark where the radar is.
        if let ro = viewModel.radarOffset, ro.east != 0 || ro.north != 0 {
            let rx = cx + CGFloat(ro.east) * k
            let ry = cy - CGFloat(ro.north) * k
            if onScreen.contains(CGPoint(x: rx, y: ry)) {
                let mark = Path(ellipseIn: CGRect(x: rx - 5, y: ry - 5, width: 10, height: 10))
                context.stroke(mark, with: .color(colorSweep), lineWidth: 1.5)
            }
        }
        // Labels off: only the tapped plane keeps one.
        // Aircraft on the ground keep their blip but not a label, unless
        // tapped or followed: near a busy airport (Atlanta, in the app's
        // around-me mode) dozens of parked and taxiing aircraft piled their
        // labels into a column over the airfield. Zoomed far out, labels
        // would cover the map: only the tapped one then.
        // A watched one keeps its tag as the followed one does.
        let keep: (PlaneState) -> Bool = { $0.hex == viewModel.selectedHex || $0.hex == viewModel.followHex || watched.contains($0.hex) }
        let crowded = viewModel.rangeNm > viewModel.ringNm * 4
        let visible = (viewModel.labelMode == .off || crowded)
            ? inView.filter(keep)
            : inView.filter { $0.alt != .ground || keep($0) }
        for p in inView where !visible.contains(where: { $0 === p }) { p.clearLabel() }

        // pass 2: measure, then place (#122). Each frame used to start every
        // tag from beside its blip and push overlapping pairs apart, in the
        // order of a dictionary rebuilt at every poll: a crowd never came to
        // rest, and settled differently every 5 s, so tags shuffled up and
        // down without end. Now, in a fixed order, a tag keeps the slot it
        // has while it fits (going back beside its blip when that frees up),
        // and only then do new or pushed-out tags take the nearest free
        // slot. With no room a tag's label waits, hidden. A tag moves only
        // when it must, and the screen's edges and controls are walls.
        var size: [ObjectIdentifier: CGSize] = [:]
        for p in visible {
            let metrics = measure(labelContent(for: p), context: context)
            p.labelW = metrics.size.width
            p.labelH = metrics.size.height
            // Room is measured in whole steps of width and kept while the
            // tag shrinks a little, so a number gaining or losing a digit
            // does not move a crowd.
            let want = CGSize(width: (metrics.size.width / 8).rounded(.up) * 8, height: metrics.size.height)
            var room = p.labelRoom ?? want
            room.width = (want.width > room.width || want.width < room.width * 0.7) ? want.width : room.width
            room.height = (want.height > room.height || want.height < room.height * 0.7) ? want.height : room.height
            p.labelRoom = room
            size[ObjectIdentifier(p)] = room
        }
        let bounds = CGRect(origin: .zero, size: canvasSize).insetBy(dx: 2, dy: 2)
        var placed: [CGRect] = walls + watchTags
        func fits(_ r: CGRect, clear: CGFloat) -> Bool {
            guard bounds.contains(r) else { return false }
            let grown = r.insetBy(dx: -clear, dy: -clear)
            return !placed.contains { $0.intersects(grown) }
        }
        func rank(_ p: PlaneState) -> Int {
            if p.hex == viewModel.selectedHex || p.hex == viewModel.followHex { return 0 }
            if watched.contains(p.hex) { return 0 }
            return p.isNetwork ? 2 : 1
        }
        let ordered = visible.sorted { a, b in
            let ra = rank(a), rb = rank(b)
            return ra != rb ? ra < rb : a.hex < b.hex
        }
        // Where each tag's slot is, by side and height, and its rectangle.
        func sizeOf(_ p: PlaneState) -> CGSize { size[ObjectIdentifier(p)] ?? CGSize(width: p.labelW, height: p.labelH) }
        func slot(_ p: PlaneState, _ left: Bool, _ dy: CGFloat) -> CGRect {
            let sz = sizeOf(p)
            let gap = gapOf(p)
            let x = left ? p.anchorX - gap - sz.width : p.anchorX + gap
            return CGRect(x: x, y: p.anchorY - sz.height / 2 + dy, width: sz.width, height: sz.height)
        }
        // the side beside the blip, with room either way before it changes
        func preferLeft(_ p: PlaneState) -> Bool {
            let wasLeft = p.labelSlot != nil && p.labelSide == .left
            return p.anchorX > canvasSize.width * (wasLeft ? 0.74 : 0.80)
        }
        var chosen: [ObjectIdentifier: (left: Bool, dy: CGFloat)] = [:]
        // Tags that had a slot go first, so a newcomer never takes a place
        // from one already there: back beside its blip if that is free of
        // everything (the other tags' slots included), else where it was
        // while that still fits.
        var held: [ObjectIdentifier: CGRect] = [:]
        for p in ordered { if let dy = p.labelSlot { held[ObjectIdentifier(p)] = slot(p, p.labelSide == .left, dy) } }
        // pushed out of their slots: these look for a new one before any
        // newcomer does, so a tag on the screen is not swapped for one that
        // was not
        var pushed: [PlaneState] = []
        var newcomers: [PlaneState] = []
        for p in ordered {
            let id = ObjectIdentifier(p)
            guard let was = held[id], let dy = p.labelSlot else { newcomers.append(p); continue }
            let left = preferLeft(p)
            let home = slot(p, left, 0)
            // home again only with room to spare, more than a tag can grow
            // by a digit, so it does not go home and get pushed out by turns
            let homeClear = labelMargin + 8
            let grown = home.insetBy(dx: -homeClear, dy: -homeClear)
            let othersClear = !held.contains { $0.key != id && chosen[$0.key] == nil && $0.value.intersects(grown) }
            if dy != 0 || left != (p.labelSide == .left), othersClear, fits(home, clear: homeClear) {
                chosen[id] = (left, 0)
                placed.append(home)
            } else if fits(was, clear: -labelKeepOverlap) {
                chosen[id] = (p.labelSide == .left, dy)
                placed.append(was)
            } else {
                pushed.append(p)
            }
            held[id] = nil
        }
        // Then the rest, new or pushed out: the nearest free slot, up or
        // down a half-height at a time, this side before the other. With
        // none free the label waits, hidden, and the blip stays: a pile of
        // tags over each other could not be read anyway. The tapped or
        // followed aircraft always keeps its tag.
        for p in pushed + newcomers {
            let sz = sizeOf(p)
            let left = preferLeft(p)
            let step = sz.height / 2 + labelMargin
            let upFirst = (p.labelSlot ?? -1) <= 0
            var tries: [(left: Bool, dy: CGFloat, cost: CGFloat)] = [(left, 0, 0), (!left, 0, sz.height)]
            for k in 1...labelSlotSteps {
                let d = step * CGFloat(k)
                for side in [left, !left] {
                    let extra: CGFloat = side == left ? 0 : sz.height
                    tries.append((side, upFirst ? -d : d, d + extra))
                    tries.append((side, upFirst ? d : -d, d + extra + 0.5))
                }
            }
            tries.sort { $0.cost < $1.cost }
            if let t = tries.first(where: { fits(slot(p, $0.left, $0.dy), clear: labelMargin) }) {
                chosen[ObjectIdentifier(p)] = (t.left, t.dy)
                placed.append(slot(p, t.left, t.dy))
            } else if rank(p) == 0 {
                chosen[ObjectIdentifier(p)] = (left, 0)
                placed.append(slot(p, left, 0))
            }
        }
        for p in visible {
            guard let c = chosen[ObjectIdentifier(p)] else { p.clearLabel(); continue }
            p.labelSide = c.left ? .left : .right
            p.labelSlot = c.dy
            // drawn from the blip, easing toward the slot: a new tag starts
            // there, a moved one glides
            let toX = c.left ? -gapOf(p) - p.labelW : gapOf(p)
            let toY = c.dy - p.labelH / 2
            if let ox = p.labelOffX, let oy = p.labelOffY {
                p.labelOffX = ox + (toX - ox) * springAlpha
                p.labelOffY = oy + (toY - oy) * springAlpha
            } else {
                p.labelOffX = toX
                p.labelOffY = toY
            }
        }

        // What the color key names, as drawn on the screen this frame (#222):
        // only marks there, as the watch marks above are drawn.
        let shownSpots = spots.filter { onScreen.contains($0.at) }
        // its path can be on the screen when the aircraft is not
        let screen = CGRect(origin: .zero, size: canvasSize)
        let roughDrawn = spots.contains { s in
            s.mark.pathShown && (viewModel.turbulence[s.mark.id] ?? []).contains { part in
                let at = part.points.map { point(Coordinate(lat: $0[0], lon: $0[1]), cx: cx, cy: cy, k: k) }
                return zip(at, at.dropFirst()).contains { WatchMapShape.crosses($0, $1, screen) }
            }
        }
        let full = viewModel.labelMode == .full
        viewModel.mapDrew(RadarViewModel.KeyMarks(
            watched: shownSpots.contains { !($0.mark.hex != nil && $0.mark.hex == viewModel.followHex) },
            estimate: inView.contains { isEstimate($0) } || shownSpots.contains { $0.mark.estimated },
            path: shownSpots.contains { $0.mark.pathShown && $0.mark.destination?.count == 2 },
            turbulence: roughDrawn,
            badge: visible.contains { chosen[ObjectIdentifier($0)] != nil && (full || $0.hex == viewModel.selectedHex) && $0.hasAirlineBadge }))

        // pass 3: draw leader line + label box, kept on the screen (where it
        // is drawn only: the slot itself is never moved by this)
        for p in visible {
            guard let ox = p.labelOffX, let oy = p.labelOffY else { continue }
            let lx = (max(2, min(canvasSize.width - p.labelW - 2, p.anchorX + ox)) * 2).rounded() / 2
            let ly = (max(2, min(canvasSize.height - p.labelH - 2, p.anchorY + oy)) * 2).rounded() / 2
            p.labelX = lx           // for tapping (RadarViewModel.plane(at:))
            p.labelY = ly

            let attachX = p.labelSide == .right ? lx : lx + p.labelW
            let attachY = max(ly, min(p.anchorY, ly + p.labelH))

            var leader = Path()
            leader.move(to: CGPoint(x: p.anchorX, y: p.anchorY))
            leader.addLine(to: CGPoint(x: attachX, y: attachY))
            context.stroke(leader, with: .color(isFollowed(p) ? pal.follow.opacity(0.8) : p.color.opacity(0.55)), lineWidth: 1)

            drawLabel(&context, p: p, at: CGPoint(x: lx, y: ly))
        }
    }

    /// Where it has been (#58): a line through its reported positions,
    /// dimming with age, and one live segment from the last report to the
    /// blip, which is never stored. Dashed for the network's aircraft, as on
    /// the kiosk.
    private func drawTrail(_ context: inout GraphicsContext, p: PlaneState, cx: CGFloat, cy: CGFloat, k: CGFloat, now: Date) {
        let fixes = p.history
        guard let last = fixes.last else { return }
        let style = StrokeStyle(lineWidth: p.isNetwork ? 1.6 : 2, lineCap: .round, lineJoin: .round,
                                dash: p.isNetwork ? [5, 4] : [])
        let base = p.isNetwork ? 0.75 : 0.9
        if fixes.count >= 2 {
            var from = point(Coordinate(lat: fixes[0].lat, lon: fixes[0].lon), cx: cx, cy: cy, k: k)
            for f in fixes.dropFirst() {
                let to = point(Coordinate(lat: f.lat, lon: f.lon), cx: cx, cy: cy, k: k)
                let age = now.timeIntervalSince(f.at)
                let a = max(trailFloor, 1 - age / trailFade) * base
                var seg = Path()
                seg.move(to: from); seg.addLine(to: to)
                context.stroke(seg, with: .color(p.color.opacity(a)), style: style)
                from = to
            }
        }
        var live = Path()
        live.move(to: point(Coordinate(lat: last.lat, lon: last.lon), cx: cx, cy: cy, k: k))
        live.addLine(to: CGPoint(x: p.anchorX, y: p.anchorY))
        if isEstimate(p) {
            // Missing (#147, 2026-12-17): from its last report to the
            // estimate is only the way it is thought to have gone, faint and
            // dotted, not a flown track.
            context.stroke(live, with: .color(p.color.opacity(0.3)),
                           style: StrokeStyle(lineWidth: 1.2, lineCap: .round, dash: [1.5, 5]))
        } else {
            context.stroke(live, with: .color(p.color.opacity(base)), style: style)
        }
    }

    /// The followed aircraft (#147 follow-up, 2026-12-17).
    private func isFollowed(_ p: PlaneState) -> Bool { p.hex == viewModel.followHex }

    /// How far from its blip a tag sits: the followed one's clear of its rings.
    private func gapOf(_ p: PlaneState) -> CGFloat {
        if !isFollowed(p), isWatched(p) { return watchRingPt + 9 * uiScale }
        return isFollowed(p) ? followRingPt(pulse: 1) + 3 : labelGap
    }

    /// The followed aircraft's outer ring, in points, at the top of a pulse
    /// (pulse 1) or the bottom (0).
    private func followRingPt(pulse: Double) -> CGFloat { (25 + 3 * CGFloat(pulse)) * uiScale }

    /// The followed aircraft's mark (#147 follow-up, 2026-12-17): a double
    /// ring in the theme's follow color, the outer one pulsing gently (and
    /// still, with no pulse, when Reduce Motion is on), with ticks, so it
    /// reads as followed among any number of others. Missing, the rings are
    /// dashed and still, faint: an estimate, not a sighting. Off the screen
    /// (the owner has moved the map away), a pointer at the edge toward it,
    /// with its name; a tap on it puts the view back on it.
    private func drawFollowMark(_ context: inout GraphicsContext, cx: CGFloat, cy: CGFloat, k: CGFloat, canvasSize: CGSize, now: Date, walls: [CGRect]) {
        viewModel.followPointerRect = nil
        guard viewModel.followHex != nil else { return }
        let blip = viewModel.followHex.flatMap { h in viewModel.allPlanes.first { $0.hex == h && $0.displayCoordinate != nil } }
        let at: CGPoint
        if let blip { at = CGPoint(x: blip.anchorX, y: blip.anchorY) }
        else if let e = viewModel.followEstimate(at: now) { at = point(e, cx: cx, cy: cy, k: k) }
        else { return }
        let color = pal.follow
        let searching = viewModel.followSearching
        let s = uiScale
        if CGRect(origin: .zero, size: canvasSize).contains(at) {
            let pulse = reduceMotion || searching ? 0 : (sin(now.timeIntervalSinceReferenceDate * 2 * .pi / 1.6) + 1) / 2
            let inner = 20 * s, outer = followRingPt(pulse: pulse)
            func ring(_ r: CGFloat) -> Path { Path(ellipseIn: CGRect(x: at.x - r, y: at.y - r, width: r * 2, height: r * 2)) }
            if searching {
                context.stroke(ring(inner), with: .color(color.opacity(0.7)), style: StrokeStyle(lineWidth: 1.5, dash: [4, 4]))
                context.stroke(ring(outer), with: .color(color.opacity(0.4)), style: StrokeStyle(lineWidth: 1, dash: [2, 5]))
            } else {
                // a halo of the background under the rings, for any map
                context.stroke(ring(inner), with: .color(pal.bg.opacity(0.55)), lineWidth: 4.5)
                context.stroke(ring(inner), with: .color(color), lineWidth: 2)
                context.stroke(ring(outer), with: .color(color.opacity(0.85 - 0.5 * pulse)), lineWidth: 1.3)
                var ticks = Path()
                for a in stride(from: 0.0, to: 2 * .pi, by: .pi / 2) {
                    let dx = CGFloat(cos(a)), dy = CGFloat(sin(a))
                    ticks.move(to: CGPoint(x: at.x + dx * (inner + 1), y: at.y + dy * (inner + 1)))
                    ticks.addLine(to: CGPoint(x: at.x + dx * (inner + 7 * s), y: at.y + dy * (inner + 7 * s)))
                }
                context.stroke(ticks, with: .color(color), style: StrokeStyle(lineWidth: 2, lineCap: .round))
            }
            // no blip to carry a tag (a relaunch, until it is found): its name
            if blip == nil {
                // a watched one's mark draws a blip and a tag of its own there
                if !viewModel.watchMarks.contains(where: { $0.hex == viewModel.followHex && !WatchMapShape.ended($0) }) {
                    context.draw(Text(viewModel.followName).font(fontCallsign).foregroundColor(color.opacity(0.8)),
                                 at: CGPoint(x: at.x, y: at.y + outer + 4), anchor: .top)
                }
            }
            return
        }
        // Off the screen: where the line from the middle to it leaves the
        // screen, in from the edge, inside the safe area and clear of the
        // screen's own controls and words (#147 follow-up review,
        // 2026-12-17): due north it sat under the Dynamic Island and the top
        // bar's buttons, and its name under the logo.
        let m = 30 * s
        let room = CGRect(x: safeArea.leading + m, y: safeArea.top + m,
                          width: canvasSize.width - safeArea.leading - safeArea.trailing - 2 * m,
                          height: canvasSize.height - safeArea.top - safeArea.bottom - 2 * m)
        guard room.width > 0, room.height > 0 else { return }
        let angle = atan2(at.y - cy, at.x - cx)
        let ux = CGFloat(cos(angle)), uy = CGFloat(sin(angle))
        let tx = ux > 0.001 ? (room.maxX - cx) / ux : ux < -0.001 ? (room.minX - cx) / ux : .greatestFiniteMagnitude
        let ty = uy > 0.001 ? (room.maxY - cy) / uy : uy < -0.001 ? (room.minY - cy) / uy : .greatestFiniteMagnitude
        let name = context.resolve(Text(viewModel.followName).font(fontCallsign).foregroundColor(color))
        let size = name.measure(in: CGSize(width: 300, height: 40))
        let words = CGRect(x: safeArea.leading + 4, y: safeArea.top + 4,
                           width: canvasSize.width - safeArea.leading - safeArea.trailing - 8,
                           height: canvasSize.height - safeArea.top - safeArea.bottom - 8)
        // the pointer `t` points out along the line, and its name inward of it
        func place(_ t: CGFloat) -> (edge: CGPoint, arrow: CGRect, label: CGRect) {
            let edge = CGPoint(x: cx + ux * t, y: cy + uy * t)
            let arrow = CGRect(x: edge.x - 12 * s, y: edge.y - 12 * s, width: 24 * s, height: 24 * s)
            let back = CGPoint(x: edge.x - ux * (16 * s + size.width / 2), y: edge.y - uy * (14 * s + size.height / 2))
            let x = max(words.minX + size.width / 2, min(words.maxX - size.width / 2, back.x))
            let y = max(words.minY + size.height / 2, min(words.maxY - size.height / 2, back.y))
            return (edge, arrow, CGRect(x: x - size.width / 2 - 4, y: y - size.height / 2 - 2, width: size.width + 8, height: size.height + 4))
        }
        // In along the line, a few points at a time, until neither the
        // pointer nor its name is under a control; no further in than
        // halfway, so it still reads as at the edge.
        let out = max(0, min(tx, ty))
        var t = out
        var spot = place(t)
        while t - 4 >= out / 2, walls.contains(where: { $0.intersects(spot.arrow) || $0.intersects(spot.label) }) {
            t -= 4
            spot = place(t)
        }
        var arrow = Path()
        arrow.move(to: CGPoint(x: 11, y: 0))
        arrow.addLine(to: CGPoint(x: -7, y: -8))
        arrow.addLine(to: CGPoint(x: -3, y: 0))
        arrow.addLine(to: CGPoint(x: -7, y: 8))
        arrow.closeSubpath()
        context.drawLayer { ctx in
            ctx.translateBy(x: spot.edge.x, y: spot.edge.y)
            ctx.rotate(by: .radians(angle))
            ctx.scaleBy(x: s, y: s)
            ctx.stroke(arrow, with: .color(pal.bg.opacity(0.7)), lineWidth: 3)
            ctx.fill(arrow, with: .color(color.opacity(searching ? 0.55 : 1)))
        }
        context.fill(Path(roundedRect: spot.label, cornerRadius: 3), with: .color(pal.panel))
        context.draw(name, at: CGPoint(x: spot.label.midX, y: spot.label.midY), anchor: .center)
        viewModel.followPointerRect = spot.arrow.union(spot.label)
    }

    /// The followed aircraft while it is missing and looked for (#147,
    /// 2026-12-17): its blip is an estimate, drawn as one.
    /// So is a watched aircraft whose watch says its place is worked out,
    /// not heard (#165).
    private func isEstimate(_ p: PlaneState) -> Bool {
        viewModel.followSearching && p.hex == viewModel.followHex || watchEstimate(p) != nil
    }

    /// The followed aircraft while it is looked for: the follow's own
    /// estimate places it.
    private func isLookedFor(_ p: PlaneState) -> Bool {
        viewModel.followSearching && p.hex == viewModel.followHex
    }

    // MARK: - Watches: one mark, the trail, the estimated path (#161, #165, #171)

    /// A mark and where it is drawn this frame.
    private struct WatchSpot {
        let mark: WatchMark
        /// The app's own aircraft for it, when it has one with a position.
        let plane: PlaneState?
        let coordinate: Coordinate
        let at: CGPoint
    }

    /// The watch mark's ring, inside the tapped ring and the follow's.
    private var watchRingPt: CGFloat { 16 * uiScale }

    private func isWatched(_ p: PlaneState) -> Bool {
        let marks = viewModel.watchMarks
        return !marks.isEmpty && marks.contains { $0.hex == p.hex && !WatchMapShape.ended($0) }
    }

    /// Where a watched aircraft's watch works out it is, when that is an
    /// estimate; nothing for one that is heard, or not watched.
    private func watchEstimate(_ p: PlaneState) -> Coordinate? {
        let marks = viewModel.watchMarks
        guard !marks.isEmpty, let m = marks.first(where: { $0.hex == p.hex }), m.estimated, !WatchMapShape.ended(m),
              let at = m.position, at.count == 2 else { return nil }
        return Coordinate(lat: at[0], lon: at[1])
    }

    /// What VoiceOver reads for each mark that has a place.
    private var spokenMarks: [(id: UUID, words: String)] {
        let c = viewModel.viewCentre
        return viewModel.watchMarks.compactMap { m in
            WatchMapShape.spoken(m, centre: [c.lat, c.lon]).map { (m.id, $0) }
        }
    }

    /// Under the blips, for one mark: a watched flight's trail, and the
    /// dashed line from where it is to where it is going.
    ///
    /// The trail (#171) is solid through its points and dashed across a gap
    /// in what was heard, colored by height as the blips are, and does not
    /// fade: it is the whole flight. From its last point to the blip is
    /// solid while the aircraft is heard, faint and dotted while its place
    /// is an estimate.
    ///
    /// The path (#165) is a great circle, which is only the short way there
    /// and not the way it will fly: it is dashed, fainter than the mark, and
    /// says "estimate" at its middle.
    private func drawWatchLines(_ context: inout GraphicsContext, _ s: WatchSpot, cx: CGFloat, cy: CGFloat, k: CGFloat, canvasSize: CGSize) {
        let screen = CGRect(origin: .zero, size: canvasSize)
        let m = s.mark
        func at(_ p: WatchTrail.Point) -> CGPoint { point(Coordinate(lat: p.lat, lon: p.lon), cx: cx, cy: cy, k: k) }
        func color(_ p: WatchTrail.Point) -> Color { p.altFt.map { pal.altColor(.feet($0)) } ?? pal.altColor(.ground) }

        drawWatchTrail(&context, m, cx: cx, cy: cy, k: k, canvasSize: canvasSize)
        if m.kind == .flight, let last = m.trail.last {
            let solid = StrokeStyle(lineWidth: 2, lineCap: .round, lineJoin: .round)
            let from = at(last)
            if WatchMapShape.crosses(from, s.at, screen) {
                var live = Path()
                live.move(to: from); live.addLine(to: s.at)
                if m.estimated {
                    context.stroke(live, with: .color(color(last).opacity(0.3)),
                                   style: StrokeStyle(lineWidth: 1.2, lineCap: .round, dash: [1.5, 5]))
                } else {
                    context.stroke(live, with: .color(color(last).opacity(0.85)), style: solid)
                }
            }
        }
        drawWatchPath(&context, s, cx: cx, cy: cy, k: k, canvasSize: canvasSize)
    }

    /// A watched flight's kept trail alone: all that is drawn of a flight
    /// that is over, with no line on from its last point.
    private func drawWatchTrail(_ context: inout GraphicsContext, _ m: WatchMark, cx: CGFloat, cy: CGFloat, k: CGFloat, canvasSize: CGSize) {
        let screen = CGRect(origin: .zero, size: canvasSize)
        func at(_ p: WatchTrail.Point) -> CGPoint { point(Coordinate(lat: p.lat, lon: p.lon), cx: cx, cy: cy, k: k) }
        func color(_ p: WatchTrail.Point) -> Color { p.altFt.map { pal.altColor(.feet($0)) } ?? pal.altColor(.ground) }

        if m.kind == .flight, !m.trail.isEmpty {
            let lines = WatchMapShape.lines(m.trail)
            let solid = StrokeStyle(lineWidth: 2, lineCap: .round, lineJoin: .round)
            for run in lines.solid where run.count >= 2 {
                var from = at(run[0])
                for p in run.dropFirst() {
                    let to = at(p)
                    // only what is on the screen: a trail is up to 2,000 points
                    if WatchMapShape.crosses(from, to, screen) {
                        var seg = Path()
                        seg.move(to: from); seg.addLine(to: to)
                        context.stroke(seg, with: .color(color(p).opacity(0.85)), style: solid)
                    }
                    from = to
                }
            }
            for gap in lines.gaps where gap.count == 2 {
                let from = at(gap[0]), to = at(gap[1])
                guard WatchMapShape.crosses(from, to, screen) else { continue }
                var seg = Path()
                seg.move(to: from); seg.addLine(to: to)
                context.stroke(seg, with: .color(color(gap[1]).opacity(0.6)),
                               style: StrokeStyle(lineWidth: 1.5, lineCap: .round, dash: [2, 6]))
            }
        }
    }

    /// The dashed line from where a watched flight is to where it is going.
    private func drawWatchPath(_ context: inout GraphicsContext, _ s: WatchSpot, cx: CGFloat, cy: CGFloat, k: CGFloat, canvasSize: CGSize) {
        let screen = CGRect(origin: .zero, size: canvasSize)
        let m = s.mark
        guard m.pathShown, let d = m.destination, d.count == 2 else { return }
        let here = [s.coordinate.lat, s.coordinate.lon]
        let samples = WatchMapShape.path(from: here, to: d)
        guard samples.count >= 2 else { return }
        var path = Path()
        var from = s.at
        var drawing = false
        var points = [s.at]
        for c in samples.dropFirst() {
            let to = point(Coordinate(lat: c[0], lon: c[1]), cx: cx, cy: cy, k: k)
            points.append(to)
            if WatchMapShape.crosses(from, to, screen) {
                if !drawing { path.move(to: from) }
                path.addLine(to: to)
                drawing = true
            } else {
                drawing = false
            }
            from = to
        }
        // Where turbulence or storms are forecast or reported on that line
        // (#256): a wide band with an edge, under the dashes. The trail's
        // colors say how high it flew, one of them orange, and it is a thin
        // line with no edge, so the two are not taken for each other. The
        // mildest first, so that the worst is on top where they meet.
        for part in (viewModel.turbulence[m.id] ?? []).sorted(by: { $0.level.rawValue < $1.level.rawValue }) {
            var rough = Path()
            var on = false
            for (a, b) in zip(part.points, part.points.dropFirst()) {
                let from = point(Coordinate(lat: a[0], lon: a[1]), cx: cx, cy: cy, k: k)
                let to = point(Coordinate(lat: b[0], lon: b[1]), cx: cx, cy: cy, k: k)
                if WatchMapShape.crosses(from, to, screen) {
                    if !on { rough.move(to: from) }
                    rough.addLine(to: to)
                    on = true
                } else {
                    on = false
                }
            }
            let look = ColorKey.rough[part.level.rawValue]
            context.stroke(rough, with: .color(ColorKey.roughEdge(pal)),
                           style: StrokeStyle(lineWidth: look.width * uiScale + 3, lineCap: .round, lineJoin: .round))
            context.stroke(rough, with: .color(look.color),
                           style: StrokeStyle(lineWidth: look.width * uiScale, lineCap: .round, lineJoin: .round))
        }
        context.stroke(path, with: .color(pal.follow.opacity(0.5)),
                       style: StrokeStyle(lineWidth: 1.5, lineCap: .round, dash: [6, 5]))
        // The word, at the middle of the part of the line that is on the
        // screen, when there is line enough to carry it. (At the middle of
        // the whole way there it was off the screen for any flight far from
        // its destination, and the line read as a route.)
        guard let middle = WatchMapShape.wordSpot(points, in: screen.insetBy(dx: 30, dy: 12), least: 90 * uiScale) else { return }
        let word = context.resolve(Text("estimate").font(fontLine).foregroundColor(pal.follow.opacity(0.9)))
        let size = word.measure(in: CGSize(width: 200, height: 40))
        let box = CGRect(x: middle.x - size.width / 2 - 4, y: middle.y - size.height / 2 - 2, width: size.width + 8, height: size.height + 4)
        context.fill(Path(roundedRect: box, cornerRadius: 3), with: .color(pal.panel))
        context.draw(word, at: middle, anchor: .center)
    }

    /// Over the blips, for one mark on the screen (#161): a ring round the
    /// blip in the follow color, with a small badge at its upper right that
    /// says what kind of watch it is. The followed one has its rings
    /// already, and gets only the badge, on the outer one. An estimate's
    /// ring is dashed.
    ///
    /// When the app has no aircraft for it (nothing in the radar's picture
    /// or the network's), the mark draws a blip of its own there, hollow
    /// for an estimate, and a tag, which is returned so other tags keep off.
    private func drawWatchMark(_ context: inout GraphicsContext, _ s: WatchSpot, canvasSize: CGSize) -> CGRect? {
        let m = s.mark
        let at = s.at
        let color = pal.follow
        let followed = m.hex != nil && m.hex == viewModel.followHex
        let u = uiScale

        if s.plane == nil {
            // a scheduled airline's flight is an airliner; an estimate, the plain arrow
            let mark = Self.mark(WatchMapShape.markKind(m))
            // pointed along its track, or toward where it is going
            let here = [s.coordinate.lat, s.coordinate.lon]
            let heading = m.track ?? m.destination.flatMap { $0.count == 2 ? WatchMapShape.bearingDeg(here, $0) : nil } ?? 0
            context.drawLayer { ctx in
                ctx.translateBy(x: at.x, y: at.y)
                ctx.rotate(by: .radians(heading * .pi / 180))
                ctx.scaleBy(x: u * (followed ? 1.25 : 1), y: u * (followed ? 1.25 : 1))
                if m.estimated {
                    ctx.stroke(mark.path, with: .color(color.opacity(0.7)), style: StrokeStyle(lineWidth: 1.4, dash: [2, 2]))
                } else {
                    mark.drawHollow(&ctx, color)
                }
            }
        }

        let ringR = followed ? followRingPt(pulse: 1) : watchRingPt
        if !followed {
            let ring = Path(ellipseIn: CGRect(x: at.x - ringR, y: at.y - ringR, width: ringR * 2, height: ringR * 2))
            if m.estimated {
                context.stroke(ring, with: .color(color.opacity(0.7)), style: StrokeStyle(lineWidth: 1.5, dash: [3, 3]))
            } else {
                context.stroke(ring, with: .color(pal.bg.opacity(0.55)), lineWidth: 4)
                context.stroke(ring, with: .color(color), lineWidth: 1.5)
            }
        }
        // the badge, at the ring's upper right
        let br = 7 * u
        let bc = CGPoint(x: at.x + ringR * 0.707, y: at.y - ringR * 0.707)
        let badge = Path(ellipseIn: CGRect(x: bc.x - br, y: bc.y - br, width: br * 2, height: br * 2))
        context.fill(badge, with: .color(pal.panel))
        context.stroke(badge, with: .color(color), lineWidth: 1)
        var symbol = context.resolve(Image(systemName: WatchMapShape.symbol(for: m.kind)))
        symbol.shading = .color(color)
        let fit = min((br * 2 - 5) / max(1, symbol.size.width), (br * 2 - 5) / max(1, symbol.size.height))
        let sw = symbol.size.width * fit, sh = symbol.size.height * fit
        context.draw(symbol, in: CGRect(x: bc.x - sw / 2, y: bc.y - sh / 2, width: sw, height: sh))

        guard s.plane == nil else { return nil }
        // its own tag, beside it: the callsign, and the word when it is an estimate
        let lines = WatchMapShape.tagLines(m)
        let texts = lines.enumerated().map { i, line in
            context.resolve(Text(line).font(i == 0 ? fontCallsign : fontLine).foregroundColor(i == 0 ? color : colorTextDim))
        }
        let sizes = texts.map { $0.measure(in: CGSize(width: 400, height: 100)) }
        let pad: CGFloat = 6
        let w = (sizes.map(\.width).max() ?? 0) + pad * 2
        let h = sizes.map(\.height).reduce(0, +) + 2 * CGFloat(max(0, sizes.count - 1)) + pad * 2
        let gap = ringR + 9 * u
        let left = at.x > canvasSize.width * 0.8
        let x = max(2, min(canvasSize.width - w - 2, left ? at.x - gap - w : at.x + gap))
        let y = max(2, min(canvasSize.height - h - 2, at.y - h / 2))
        let rect = CGRect(x: x, y: y, width: w, height: h)
        let bg = Path(roundedRect: rect, cornerRadius: 3)
        context.fill(bg, with: .color(pal.panel))
        context.stroke(bg, with: .color(color.opacity(m.estimated ? 0.5 : 0.9)), lineWidth: 1.5)
        var ty = rect.minY + pad
        for (text, size) in zip(texts, sizes) {
            context.draw(text, at: CGPoint(x: rect.minX + pad, y: ty), anchor: .topLeading)
            ty += size.height + 2
        }
        return rect
    }

    /// Past this many aircraft on the screen, the network's are dots.
    static let denseFrom = 500

    /// An aircraft's mark, nose up, its middle at zero: the drawing of its
    /// kind (AircraftArt), small, as on the radar's own screen, or the arrow
    /// when its kind is not known. A balloon has no nose to point.
    struct Mark {
        let path: Path; let isArrow: Bool; let turns: Bool
        /// Room inside for half a fill; on the rest a full outline would cover
        /// it all, and look like one heard here.
        var isBroad = true

        /// Half filled: a public network's report.
        func drawHollow(_ ctx: inout GraphicsContext, _ color: Color) {
            ctx.fill(path, with: .color(color.opacity(0.45)))
            ctx.stroke(path, with: .color(color.opacity(isBroad ? 1 : 0.75)),
                       style: StrokeStyle(lineWidth: isArrow ? 1.8 : isBroad ? 1.3 : 0.6, lineJoin: .round))
        }
    }
    private static let broad: Set<AircraftKind> = [.airlinerNarrow, .airlinerWide, .militaryJet, .balloon]
    static func mark(_ kind: AircraftKind) -> Mark { marks[kind] ?? arrow }
    private static let arrow: Mark = {
        var tri = Path()
        tri.move(to: CGPoint(x: 0, y: -9))
        tri.addLine(to: CGPoint(x: 6, y: 7))
        tri.addLine(to: CGPoint(x: 0, y: 3))
        tri.addLine(to: CGPoint(x: -6, y: 7))
        tri.closeSubpath()
        return Mark(path: tri, isArrow: true, turns: true)
    }()
    private static let marks: [AircraftKind: Mark] = {
        let art = AircraftArt.shared
        var out: [AircraftKind: Mark] = [:]
        for kind in AircraftKind.allCases {
            guard let size = art.marks.sizes[kind.rawValue], let o = art.outlines[kind.rawValue], let steps = AircraftArt.steps(o.path) else { continue }
            let box = CGRect(x: -size / 2, y: -size / 2, width: size, height: size)
            out[kind] = Mark(path: OutlineShape(steps: steps).path(in: box), isArrow: false, turns: kind != .balloon, isBroad: broad.contains(kind))
        }
        return out
    }()

    private func drawBlip(_ context: inout GraphicsContext, p: PlaneState, dense: Bool = false) {
        if dense && p.isNetwork && p.hex != viewModel.selectedHex && p.hex != viewModel.followHex && !isWatched(p) {
            let r = 2.5 * uiScale
            context.fill(Path(ellipseIn: CGRect(x: p.anchorX - r, y: p.anchorY - r, width: r * 2, height: r * 2)),
                         with: .color(p.color.opacity(0.85)))
            return
        }
        if p.hex == viewModel.selectedHex {
            // outside a tracked one's ring (16), inside a followed one's (20)
            let r = (isFollowed(p) ? 16 : 19) * uiScale
            let ring = Path(ellipseIn: CGRect(x: p.anchorX - r, y: p.anchorY - r, width: r * 2, height: r * 2))
            context.stroke(ring, with: .color(pal.text.opacity(0.85)), lineWidth: 1.5)
        }
        // an estimate is the plain arrow, as in the key
        let mark = Self.mark(isEstimate(p) ? .unknown : p.markKind)

        // Zoomed out past the ring, blips shrink (to half) so a region's
        // traffic reads as dots rather than a pile of arrowheads. The
        // followed one is a size up, and never shrinks (#147 follow-up).
        let zoomScale = isFollowed(p) ? 1.25 : min(1, max(0.5, viewModel.ringNm * 3 / viewModel.rangeNm))
        context.drawLayer { ctx in
            ctx.translateBy(x: p.anchorX, y: p.anchorY)
            if mark.turns { ctx.rotate(by: .radians(p.hdg * .pi / 180)) }
            ctx.scaleBy(x: uiScale * zoomScale, y: uiScale * zoomScale)
            if isEstimate(p) {
                // Where it should be, not where anyone saw it (#147,
                // 2026-12-17): an outline only, faint, no glow, inside the
                // dashed ring.
                ctx.stroke(mark.path, with: .color(p.color.opacity(0.5)), style: StrokeStyle(lineWidth: 1.4, dash: [2, 2]))
            } else if p.isNetwork {
                // Reported by a public network, not heard by this radar: the
                // same shape, half filled, with a solid outline and a glow, so
                // it reads on a phone in daylight (#57) and still tells "the
                // network says it's there" from "my radar heard this".
                ctx.addFilter(.shadow(color: p.color.opacity(0.8), radius: 5))
                mark.drawHollow(&ctx, p.color)
            } else {
                ctx.addFilter(.shadow(color: p.color, radius: 6))
                ctx.fill(mark.path, with: .color(p.color))
                // thin parts, like rotor blades, still show
                if !mark.isArrow { ctx.stroke(mark.path, with: .color(p.color), style: StrokeStyle(lineWidth: 0.7, lineJoin: .round)) }
            }
        }
    }

    // MARK: - Label content & layout

    private struct LabelLine { let text: String; let font: Font; let color: Color }

    private struct LabelContent {
        let callsign: String
        let callsignColor: Color
        let badgeText: String
        let badgeColor: Color
        /// The airline's mark, when the app has it (#60).
        var badgeMark: UIImage? = nil
        /// The lines under the badge, as the kiosk's tag has them and in its
        /// order (#77, docs/aircraft-fields.md): seen before, type,
        /// altitude · speed, route, owner.
        var lines: [LabelLine] = []
    }

    private func labelContent(for p: PlaneState) -> LabelContent {
        let speedTxt = p.speed.map { "\(Int($0.rounded()))" } ?? "--"
        // Missing, its height and speed are its last report's, and say so
        // (#147, 2026-12-17).
        let last = isEstimate(p) ? "LAST " : ""
        // A watched one whose place is worked out says so in words, at the
        // end of its tag: the hollow blip alone is not enough (#161).
        let estimated = watchEstimate(p) == nil ? [] : [LabelLine(text: "ESTIMATED", font: fontLine, color: pal.follow)]
        if viewModel.labelMode != .full && p.hex != viewModel.selectedHex {
            return LabelContent(callsign: p.cs, callsignColor: p.color, badgeText: "", badgeColor: p.badgeColor,
                                lines: [LabelLine(text: last + PlaneState.altLabel(p.alt), font: fontLine, color: colorTextDim)] + estimated)
        }
        var lines: [LabelLine] = []
        // Only once it means something, as on the kiosk: "×1" on every first
        // sighting would be noise on every label.
        if let s = p.sightings, s.total > 1 {
            lines.append(LabelLine(text: "SEEN ×\(s.total)", font: fontSeen, color: pal.mid))
        }
        if let t = p.typeLabel { lines.append(LabelLine(text: t, font: fontLine, color: colorTextDim)) }
        lines.append(LabelLine(text: last + "\(PlaneState.altLabel(p.alt)) · \(speedTxt)kt", font: fontLine, color: colorTextDim))
        // The cities. A route that doesn't fit where it is stays in the
        // details, marked.
        if let r = viewModel.routeClient.route(for: p), r.plausible {
            lines.append(LabelLine(text: r.cities, font: fontLine, color: colorTextDim))
        }
        if let o = p.owner {
            lines.append(LabelLine(text: o.country.map { "\(o.name) (\($0))" } ?? o.name, font: fontOwner, color: colorTextDim))
        }
        lines += estimated
        return LabelContent(
            callsign: p.cs, callsignColor: p.color,
            badgeText: p.airlineLabel, badgeColor: p.badgeColor,
            badgeMark: AirlineLogoStore.shared.mark(for: p.airlineIcao),
            lines: lines
        )
    }

    private var fontCallsign: Font { .system(size: 11 * uiScale, weight: .bold, design: .monospaced) }
    private var fontBadge: Font { .system(size: 8 * uiScale, weight: .bold, design: .monospaced) }
    private var fontLine: Font { .system(size: 9 * uiScale, design: .monospaced) }
    private var fontSeen: Font { .system(size: 7.5 * uiScale, weight: .bold, design: .monospaced) }
    private var fontOwner: Font { .system(size: 8.5 * uiScale, design: .monospaced) }

    private struct LabelMetrics {
        let size: CGSize
        let lineHeights: [CGFloat]
    }

    private func measure(_ c: LabelContent, context: GraphicsContext) -> LabelMetrics {
        let pad: CGFloat = 6
        var lines: [(String, Font)] = [(c.callsign, fontCallsign)]
        if !c.badgeText.isEmpty { lines.append((c.badgeText, fontBadge)) }
        let markW: CGFloat = c.badgeMark == nil ? 0 : markSize(context) + 4
        for l in c.lines { lines.append((l.text, l.font)) }

        var maxW: CGFloat = 0
        var heights: [CGFloat] = []
        for (i, (text, font)) in lines.enumerated() {
            let resolved = context.resolve(Text(text).font(font))
            let sz = resolved.measure(in: CGSize(width: 400, height: 100))
            maxW = max(maxW, sz.width + (i == 1 && !c.badgeText.isEmpty ? markW + 8 : 0))
            heights.append(i == 1 && !c.badgeText.isEmpty ? max(sz.height, markSize(context) - 3) : sz.height)
        }
        let gap: CGFloat = 2
        let totalH = heights.reduce(0, +) + gap * CGFloat(heights.count - 1)
        return LabelMetrics(size: CGSize(width: maxW + pad * 2, height: totalH + pad * 2), lineHeights: heights)
    }

    private func drawLabel(_ context: inout GraphicsContext, p: PlaneState, at origin: CGPoint) {
        let content = labelContent(for: p)
        let metrics = measure(content, context: context)
        let rect = CGRect(origin: origin, size: metrics.size)

        let bg = Path(roundedRect: rect, cornerRadius: 3)
        context.fill(bg, with: .color(pal.panel))
        // the followed one's tag outlined in its mark's color (#147 follow-up)
        if isFollowed(p) {
            context.stroke(bg, with: .color(pal.follow.opacity(viewModel.followSearching ? 0.5 : 0.9)), lineWidth: 1.5)
        } else {
            context.stroke(bg, with: .color(pal.text.opacity(0.08)), lineWidth: 1)
        }

        var edge = Path()
        edge.move(to: CGPoint(x: rect.minX, y: rect.minY))
        edge.addLine(to: CGPoint(x: rect.minX, y: rect.maxY))
        context.stroke(edge, with: .color(p.color), lineWidth: 2)

        let pad: CGFloat = 6
        var y = rect.minY + pad
        let x = rect.minX + pad

        let csText = context.resolve(Text(content.callsign).font(fontCallsign).foregroundColor(content.callsignColor))
        let csSize = metrics.lineHeights[0]
        context.draw(csText, at: CGPoint(x: x, y: y), anchor: .topLeading)
        y += csSize + 2

        var lineIdx = 1
        if !content.badgeText.isEmpty {
            // badge pill, with the airline's mark in front of its name (#60)
            let badgeResolved = context.resolve(Text(content.badgeText).font(fontBadge).foregroundColor(.white))
            let badgeTextSize = badgeResolved.measure(in: CGSize(width: 400, height: 100))
            let ms = markSize(context)
            let markW: CGFloat = content.badgeMark == nil ? 0 : ms + 4
            let badgeRect = CGRect(x: x, y: y, width: badgeTextSize.width + 8 + markW, height: metrics.lineHeights[1] + 3)
            context.fill(Path(roundedRect: badgeRect, cornerRadius: 2), with: .color(content.badgeColor))
            if let mark = content.badgeMark {
                let r = CGRect(x: badgeRect.minX + 3, y: badgeRect.midY - ms / 2, width: ms, height: ms)
                context.fill(Path(roundedRect: r, cornerRadius: 2), with: .color(.white))
                context.draw(Image(uiImage: mark), in: r.insetBy(dx: 1, dy: 1))
            }
            context.draw(badgeResolved, at: CGPoint(x: badgeRect.minX + 4 + markW, y: badgeRect.minY + 1.5), anchor: .topLeading)
            y += badgeRect.height + 2
            lineIdx = 2
        }
        for l in content.lines {
            let text = context.resolve(Text(l.text).font(l.font).foregroundColor(l.color))
            context.draw(text, at: CGPoint(x: x, y: y), anchor: .topLeading)
            y += metrics.lineHeights[lineIdx] + 2
            lineIdx += 1
        }
    }

    /// The airline mark's side in a label: a touch taller than the badge text.
    private func markSize(_ context: GraphicsContext) -> CGFloat { 13 * uiScale }

}

/// One touch's pinch and drag, kept apart (#147 follow-up review,
/// 2026-12-17). The drag runs alongside the pinch, so a pinch's fingers drag
/// too: the finger left down after the other lifted moved the view a little,
/// and a drag that got past its 10 pt before the pinch was recognised did the
/// same. Either took the view off a followed aircraft and left it just beside
/// it, which read as the follow lost. Now a touch that has pinched does not
/// drag until every finger is up, and a short drag just before a pinch, from
/// a view kept on the aircraft, says to put the view back on it.
struct PinchDragGate {
    /// A drag no longer than this, just before a pinch, was the pinch's own fingers.
    static let slipPt: CGFloat = 60
    /// A drag first seen this long after a pinch ended is a new touch: the
    /// pinch's own drag never got going, so it never ended either.
    static let restS: TimeInterval = 1
    /// A pinch was in this touch.
    private(set) var pinched = false
    /// The drag was going in this touch, and its end will come.
    private var dragSeen = false
    private var travel: CGFloat = 0
    private var pinchEndedAt: Date?

    /// A pinch begins; `dragFromCentred` is the drag going meanwhile, if any,
    /// and whether the view was kept on the followed aircraft when it began.
    /// True when the view should go back on the followed aircraft.
    mutating func pinchBegan(dragFromCentred: Bool?) -> Bool {
        pinched = true
        pinchEndedAt = nil
        guard let centred = dragFromCentred else { return false }
        dragSeen = true
        return centred && travel <= Self.slipPt
    }

    mutating func pinchEnded(at now: Date) { pinchEndedAt = now }

    /// The drag moved, `travel` points from where the touch began: whether
    /// it may move the view.
    mutating func dragMayPan(pinching: Bool, travel t: CGFloat, at now: Date) -> Bool {
        travel = t
        defer { dragSeen = true }
        if pinching { return false }
        guard pinched else { return true }
        if !dragSeen, let e = pinchEndedAt, now.timeIntervalSince(e) > Self.restS {
            pinched = false
            return true
        }
        return false
    }

    /// Every finger up: the drag's end, or a tap.
    mutating func touchEnded() {
        pinched = false
        dragSeen = false
        travel = 0
        pinchEndedAt = nil
    }
}

/// The parts of a watch mark that are worked out, not drawn (#161, #165):
/// plain values in and out, so they are tested on their own
/// (tests/test_app_watch_map.py compiles this as it stands).
enum WatchMapShape {
    /// The dashed path to the destination has a point this often.
    static let pathStepNm = 20.0
    private static let earthNm = 3440.065

    /// What a mark's own blip is drawn as.
    static func markKind(_ m: WatchMark) -> AircraftKind { m.airliner ? .airlinerNarrow : .unknown }

    /// The badge on a mark, by what kind of watch it is.
    static func symbol(for kind: Watch.Target.Kind) -> String {
        switch kind {
        case .flight: return "airplane"
        case .aircraft: return "scope"
        case .type: return "square.stack"
        case .group: return "sparkle"
        }
    }

    /// The tag a mark draws when the app has no aircraft for it: its
    /// callsign (its name when it has none), ending "ESTIMATED" when its
    /// place is worked out.
    static func tagLines(_ m: WatchMark) -> [String] {
        [m.tag.isEmpty ? m.name : m.tag] + (m.estimated ? ["ESTIMATED"] : [])
    }

    /// A flight that has landed, or probably has (which is also how one
    /// that was over before the app was opened ends). Its watch no longer
    /// follows its aircraft, which may be flying again as another flight:
    /// the map draws the trail kept of it and nothing else. No ring, badge,
    /// blip or tag, no line on from the trail's end, and its aircraft keeps
    /// its ordinary look.
    static func ended(_ m: WatchMark) -> Bool {
        m.kind == .flight && (m.state == .landed || m.state == .probablyLanded)
    }

    /// The marks that stand for an aircraft where it is now: all but the
    /// flights that are over.
    static func live(_ marks: [WatchMark]) -> [WatchMark] { marks.filter { !ended($0) } }

    /// What VoiceOver reads for a mark; nothing for one with no place yet,
    /// or for a flight that is over.
    /// `centre` is the middle of the view, [lat, lon].
    static func spoken(_ m: WatchMark, centre: [Double]) -> String? {
        guard !ended(m), let p = m.position, p.count == 2, centre.count == 2 else { return nil }
        var words = (m.kind == .flight ? "Watched flight " : "Watched aircraft ") + m.name
        if m.estimated { words += ", estimated position" }
        let nm = Int(distanceNm(centre, p).rounded())
        if nm < 1 { return words + ", at the center" }
        return words + ", \(nm) nautical \(nm == 1 ? "mile" : "miles") \(compass(bearingDeg(centre, p))) of the center"
    }

    /// A bearing in words, to the nearest of eight.
    static func compass(_ bearing: Double) -> String {
        let names = ["north", "north-east", "east", "south-east", "south", "south-west", "west", "north-west"]
        let b = (bearing.truncatingRemainder(dividingBy: 360) + 360).truncatingRemainder(dividingBy: 360)
        return names[Int((b + 22.5) / 45) % 8]
    }

    /// A trail as the map draws it: solid through each run of points, and a
    /// dashed line across each gap, from the end of one run to the start of
    /// the next.
    static func lines(_ trail: [WatchTrail.Point]) -> (solid: [[WatchTrail.Point]], gaps: [[WatchTrail.Point]]) {
        let runs = WatchTrail.runs(trail).filter { !$0.isEmpty }
        var gaps: [[WatchTrail.Point]] = []
        for (a, b) in zip(runs, runs.dropFirst()) { gaps.append([a[a.count - 1], b[0]]) }
        return (runs, gaps)
    }

    /// The great circle from `a` to `b` ([lat, lon]) as points: both ends,
    /// and one every `stepNm` between.
    static func path(from a: [Double], to b: [Double], stepNm: Double = pathStepNm) -> [[Double]] {
        guard a.count == 2, b.count == 2, stepNm > 0 else { return [] }
        let angle = angleBetween(a, b)
        let nm = angle * earthNm
        // one spot, or the far side of the world (any way round is as short)
        guard nm > 0.01, angle < .pi - 1e-6 else { return [a, b] }
        var out = [a]
        var d = stepNm
        while d < nm - 0.001 {
            out.append(along(a, b, angle: angle, fraction: d / nm))
            d += stepNm
        }
        out.append(b)
        return out
    }

    /// Halfway along that great circle; nothing when the two are one spot.
    static func middle(from a: [Double], to b: [Double]) -> [Double]? {
        guard a.count == 2, b.count == 2 else { return nil }
        let angle = angleBetween(a, b)
        guard angle * earthNm > 0.01, angle < .pi - 1e-6 else { return nil }
        return along(a, b, angle: angle, fraction: 0.5)
    }

    /// Great-circle distance between two [lat, lon] points, in nm.
    static func distanceNm(_ a: [Double], _ b: [Double]) -> Double { angleBetween(a, b) * earthNm }

    /// The first bearing from `a` to `b`, in degrees from north, 0 to 360.
    static func bearingDeg(_ a: [Double], _ b: [Double]) -> Double {
        let p1 = a[0] * .pi / 180, p2 = b[0] * .pi / 180, dl = (b[1] - a[1]) * .pi / 180
        let y = sin(dl) * cos(p2), x = cos(p1) * sin(p2) - sin(p1) * cos(p2) * cos(dl)
        return (atan2(y, x) * 180 / .pi + 360).truncatingRemainder(dividingBy: 360)
    }

    /// The part of the line from `a` to `b` that is inside `rect`; nothing
    /// when none of it is.
    static func clipped(_ a: CGPoint, _ b: CGPoint, to rect: CGRect) -> (from: CGPoint, to: CGPoint)? {
        let dx = b.x - a.x, dy = b.y - a.y
        var t0: CGFloat = 0, t1: CGFloat = 1
        for (p, q) in [(-dx, a.x - rect.minX), (dx, rect.maxX - a.x), (-dy, a.y - rect.minY), (dy, rect.maxY - a.y)] {
            if p == 0 {
                if q < 0 { return nil }
                continue
            }
            let t = q / p
            if p < 0 {
                if t > t1 { return nil }
                t0 = max(t0, t)
            } else {
                if t < t0 { return nil }
                t1 = min(t1, t)
            }
        }
        return (CGPoint(x: a.x + t0 * dx, y: a.y + t0 * dy), CGPoint(x: a.x + t1 * dx, y: a.y + t1 * dy))
    }

    /// Where a word goes on a line drawn through `points`: halfway along
    /// the part of it that is inside `rect`. Nothing when that part is
    /// shorter than `least`.
    static func wordSpot(_ points: [CGPoint], in rect: CGRect, least: CGFloat) -> CGPoint? {
        var parts: [(from: CGPoint, to: CGPoint, length: CGFloat)] = []
        var whole: CGFloat = 0
        for (a, b) in zip(points, points.dropFirst()) {
            guard let part = clipped(a, b, to: rect) else { continue }
            let length = hypot(part.to.x - part.from.x, part.to.y - part.from.y)
            guard length > 0 else { continue }
            parts.append((part.from, part.to, length))
            whole += length
        }
        guard whole > 0, whole >= least else { return nil }
        var left = whole / 2
        for part in parts {
            if left <= part.length {
                let f = left / part.length
                return CGPoint(x: part.from.x + (part.to.x - part.from.x) * f, y: part.from.y + (part.to.y - part.from.y) * f)
            }
            left -= part.length
        }
        return parts.last?.to
    }

    /// Whether the line from `a` to `b` may cross `rect`: a line wholly to
    /// one side of it is not drawn.
    static func crosses(_ a: CGPoint, _ b: CGPoint, _ rect: CGRect) -> Bool {
        max(a.x, b.x) >= rect.minX && min(a.x, b.x) <= rect.maxX
            && max(a.y, b.y) >= rect.minY && min(a.y, b.y) <= rect.maxY
    }

    private static func vector(_ p: [Double]) -> (x: Double, y: Double, z: Double) {
        let la = p[0] * .pi / 180, lo = p[1] * .pi / 180
        return (cos(la) * cos(lo), cos(la) * sin(lo), sin(la))
    }

    /// The angle between two points as seen from the middle of the earth.
    private static func angleBetween(_ a: [Double], _ b: [Double]) -> Double {
        let p1 = a[0] * .pi / 180, p2 = b[0] * .pi / 180
        let dp = p2 - p1, dl = (b[1] - a[1]) * .pi / 180
        let h = sin(dp / 2) * sin(dp / 2) + cos(p1) * cos(p2) * sin(dl / 2) * sin(dl / 2)
        return 2 * atan2(sqrt(h), sqrt(max(0, 1 - h)))
    }

    private static func along(_ a: [Double], _ b: [Double], angle: Double, fraction f: Double) -> [Double] {
        let va = vector(a), vb = vector(b)
        let ka = sin((1 - f) * angle) / sin(angle), kb = sin(f * angle) / sin(angle)
        let x = ka * va.x + kb * vb.x, y = ka * va.y + kb * vb.y, z = ka * va.z + kb * vb.z
        return [atan2(z, sqrt(x * x + y * y)) * 180 / .pi, atan2(y, x) * 180 / .pi]
    }
}
