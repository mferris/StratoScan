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
    private let labelGap: CGFloat = 10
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
                    viewModel.drag(&dragStart, to: value.translation, radius: Double(Self.radius(geo.size)))
                }
                .onEnded { _ in dragStart = nil; gate.touchEnded() })
        }
    }

    /// A point on screen as a fraction of the view's radius from its middle.
    private func anchor(_ p: CGPoint, _ size: CGSize) -> CGPoint {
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

        // pass 1: motion, then where each is on the screen
        var inView: [PlaneState] = []
        for p in viewModel.allPlanes {
            p.bearing += Geo.bearingDelta(from: p.bearing, to: p.targetBearing) * alpha
            p.range += (p.targetRange - p.range) * alpha
            if isEstimate(p), let e = viewModel.followEstimate(at: now) {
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
            if onScreen.contains(at) { inView.append(p) } else { p.clearLabel() }
        }

        // Thousands on the screen (a wide view tiled from the network): the
        // network's aircraft become plain dots, no trail, no glow. Each glow
        // is its own layer with a blur; a few thousand of them a frame made
        // a command buffer the simulator's Metal driver could not even hand
        // over (it crashed, 2026-10-08), and a phone would not thank us
        // either. The radar's own aircraft, a few dozen at most, keep theirs.
        let dense = inView.count > Self.denseFrom
        // trails under everything else, then the blips
        for p in inView where !(dense && p.isNetwork) { drawTrail(&context, p: p, cx: cx, cy: cy, k: k, now: now) }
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
        let keep: (PlaneState) -> Bool = { $0.hex == viewModel.selectedHex || $0.hex == viewModel.followHex }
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
        var placed: [CGRect] = walls
        func fits(_ r: CGRect, clear: CGFloat) -> Bool {
            guard bounds.contains(r) else { return false }
            let grown = r.insetBy(dx: -clear, dy: -clear)
            return !placed.contains { $0.intersects(grown) }
        }
        func rank(_ p: PlaneState) -> Int {
            if p.hex == viewModel.selectedHex || p.hex == viewModel.followHex { return 0 }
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
    private func gapOf(_ p: PlaneState) -> CGFloat { isFollowed(p) ? followRingPt(pulse: 1) + 3 : labelGap }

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
                context.draw(Text(viewModel.followName).font(fontCallsign).foregroundColor(color.opacity(0.8)),
                             at: CGPoint(x: at.x, y: at.y + outer + 4), anchor: .top)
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
    private func isEstimate(_ p: PlaneState) -> Bool {
        viewModel.followSearching && p.hex == viewModel.followHex
    }

    /// Past this many aircraft on the screen, the network's are dots.
    static let denseFrom = 500

    private func drawBlip(_ context: inout GraphicsContext, p: PlaneState, dense: Bool = false) {
        if dense && p.isNetwork && p.hex != viewModel.selectedHex && p.hex != viewModel.followHex {
            let r = 2.5 * uiScale
            context.fill(Path(ellipseIn: CGRect(x: p.anchorX - r, y: p.anchorY - r, width: r * 2, height: r * 2)),
                         with: .color(p.color.opacity(0.85)))
            return
        }
        if p.hex == viewModel.selectedHex {
            let r = 16 * uiScale
            let ring = Path(ellipseIn: CGRect(x: p.anchorX - r, y: p.anchorY - r, width: r * 2, height: r * 2))
            context.stroke(ring, with: .color(pal.text.opacity(0.85)), lineWidth: 1.5)
        }
        var tri = Path()
        tri.move(to: CGPoint(x: 0, y: -9))
        tri.addLine(to: CGPoint(x: 6, y: 7))
        tri.addLine(to: CGPoint(x: 0, y: 3))
        tri.addLine(to: CGPoint(x: -6, y: 7))
        tri.closeSubpath()

        // Zoomed out past the ring, blips shrink (to half) so a region's
        // traffic reads as dots rather than a pile of arrowheads. The
        // followed one is a size up, and never shrinks (#147 follow-up).
        let zoomScale = isFollowed(p) ? 1.25 : min(1, max(0.5, viewModel.ringNm * 3 / viewModel.rangeNm))
        context.drawLayer { ctx in
            ctx.translateBy(x: p.anchorX, y: p.anchorY)
            ctx.rotate(by: .radians(p.hdg * .pi / 180))
            ctx.scaleBy(x: uiScale * zoomScale, y: uiScale * zoomScale)
            if isEstimate(p) {
                // Where it should be, not where anyone saw it (#147,
                // 2026-12-17): an outline only, faint, no glow, inside the
                // dashed ring.
                ctx.stroke(tri, with: .color(p.color.opacity(0.5)), style: StrokeStyle(lineWidth: 1.4, dash: [2, 2]))
            } else if p.isNetwork {
                // Reported by a public network, not heard by this radar: the
                // same shape, half filled, with a solid outline and a glow, so
                // it reads on a phone in daylight (#57) and still tells "the
                // network says it's there" from "my radar heard this".
                ctx.addFilter(.shadow(color: p.color.opacity(0.8), radius: 5))
                ctx.fill(tri, with: .color(p.color.opacity(0.45)))
                ctx.stroke(tri, with: .color(p.color), lineWidth: 1.8)
            } else {
                ctx.addFilter(.shadow(color: p.color, radius: 6))
                ctx.fill(tri, with: .color(p.color))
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
        if viewModel.labelMode != .full && p.hex != viewModel.selectedHex {
            return LabelContent(callsign: p.cs, callsignColor: p.color, badgeText: "", badgeColor: p.badgeColor,
                                lines: [LabelLine(text: last + PlaneState.altLabel(p.alt), font: fontLine, color: colorTextDim)])
        }
        var lines: [LabelLine] = []
        // Only once it means something, as on the kiosk: "×1" on every first
        // sighting would be noise on every label.
        if let s = p.sightings, s.total > 1 {
            lines.append(LabelLine(text: "SEEN ×\(s.total)", font: fontSeen, color: pal.mid))
        }
        if let t = p.typeLabel { lines.append(LabelLine(text: t, font: fontLine, color: colorTextDim)) }
        lines.append(LabelLine(text: last + "\(PlaneState.altLabel(p.alt)) · \(speedTxt)kt", font: fontLine, color: colorTextDim))
        if let r = viewModel.routeClient.route(for: p) {
            lines.append(LabelLine(text: r.compact, font: fontLine, color: r.plausible ? colorTextDim : pal.bad))
        }
        if let o = p.owner {
            lines.append(LabelLine(text: o.country.map { "\(o.name) (\($0))" } ?? o.name, font: fontOwner, color: colorTextDim))
        }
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
