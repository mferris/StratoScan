import AVFoundation
import CoreMotion
import SwiftUI

/// Sky view (roadmap 2.5): hold the phone up and see each aircraft's label
/// over the camera picture, where the aircraft actually is. Tap a label for
/// its details.
///
/// The camera is only a picture here; where the phone points comes from its
/// motion sensors (gravity plus compass, CMDeviceMotion), and each aircraft's
/// bearing and elevation -- from its position and altitude -- is projected
/// onto the screen. The first version used ARKit world tracking, which never
/// started on a real phone (no picture, labels frozen), and needs visual
/// features that a blank sky doesn't have anyway.
///
/// Aimed from the phone's location when allowed, the radar's otherwise. Away
/// from the radar, and only if the owner turns it on here, it also shows the
/// aircraft around the phone from the public network, through the relay --
/// the one time the phone's location leaves it, and then only as an area
/// within about 30 miles (NetworkFeed). The camera picture is never recorded or sent.
struct SkyView: View {
    @ObservedObject var viewModel: RadarViewModel
    @ObservedObject var location: PhoneLocation
    @StateObject private var motion = SkyMotion()
    @StateObject private var camera = SkyCamera()
    @State private var cameraDenied = false
    /// Questions in a row the network hasn't answered at all.
    @State private var unanswered = 0
    @State private var selected: String?
    @State private var sideways: SidewaysDetail?
    /// The one network switch (roadmap 2.21): away from the radar, Sky view
    /// shows the aircraft around the phone from the public network when it is on.
    private var nearMeOn: Bool { AircraftFeedClient.showNetwork }
    @Environment(\.dismiss) private var dismiss
    @Environment(\.horizontalSizeClass) private var sizeClass
    /// Opened from an aircraft's details ("Find in the sky"): that aircraft
    /// is always shown -- label, track, or an arrow to it -- and picked out.
    var focus: String? = nil
    /// Back to the radar with the focused aircraft selected there again.
    var backToRadar: ((String) -> Void)? = nil

    /// The aircraft being found, and the way to it: a bright yellow that
    /// stands out against sky, cloud and the other labels.
    static let findColour = Color(red: 1.0, green: 0.86, blue: 0.0)

    /// Further than this from the radar, its own aircraft no longer cover
    /// the sky overhead, so Sky view offers the ones around the phone.
    private static let awayNm = 3.0
    /// A label's frame (room for callsign, type, altitude and range); its
    /// ring's center sits 11 pt below the top.
    private static let labelSize = CGSize(width: 180, height: 88)
    private static let ringAnchor = UnitPoint(x: 0.5, y: 11 / 88)

    var body: some View {
        GeometryReader { geo in
            ZStack {
                Color.black
                CameraPreview(session: camera.session, device: camera.device)
                // what motion is measured from, on iOS 27 (#101)
                BodyAnchor { motion.measure(from: $0) }.allowsHitTesting(false)
                // redrawn 30 times a second, so labels glide between reports
                TimelineView(.animation(minimumInterval: 1.0 / 30)) { _ in
                    ZStack {
                        tracks(in: geo.size)
                        labels(in: geo.size)
                    }
                }
            }
        }
        // The size and middle the aircraft are projected with are the whole
        // screen's, as the camera picture and the labels fill it (#101); the
        // safe area's were a little off on every iPhone, and more sideways.
        .ignoresSafeArea()
        // The controls stay inside the safe area (they used to sit a fixed
        // 56 pt down, which on the iPhone Duo's outer screen put Close under
        // the camera and status icons at the top right, with no way back).
        .overlay {
            ZStack {
                VStack(spacing: 12) {
                    HStack(alignment: .top) {
                        if let focus, let back = backToRadar {
                            Button { back(focus) } label: {
                                controlLabel("Back to the radar", systemImage: "chevron.left")
                            }
                        } else {
                            Text(status)
                                .font(.caption).padding(8).background(.black.opacity(0.55)).clipShape(Capsule())
                                .foregroundStyle(.white)        // on its dark capsule in a light theme too
                        }
                        Spacer()
                        // A word on a dark capsule, as big as "Back to the
                        // radar": a bare ✕ was small, and easy to lose on a
                        // bright sky, unfolded most of all (2026-11-14).
                        Button { dismiss() } label: {
                            controlLabel("Close", systemImage: "xmark")
                                .fixedSize()        // never squeezed to "C…" by what is beside it
                        }
                        .layoutPriority(1)
                        .accessibilityLabel("Close Sky view")
                    }
                    Spacer()
                    if let focus, let p = viewModel.plane(focus) {
                        Text("Finding \(p.cs)").font(.caption.weight(.semibold))
                            .padding(8).background(.black.opacity(0.55)).clipShape(Capsule()).foregroundStyle(.white)
                    }
                    if cameraDenied { settingsPrompt("Allow the camera to see the sky behind the labels.") }
                    // refused in iOS, "Use my location" is off, or "Allow Once" is over (#211)
                    if location.notComing {
                        settingsPrompt(viewModel.hasRadar || viewModel.isDemo ? "Allow location to aim from where you stand."
                                       : "Sky view aims from where you are, and StratoScan isn't using your location.",
                                       button: location.denied ? "Open Settings" : "Use my location") { location.turnOn() }
                    }
                    if isAway && !nearMeOn { nearMePrompt }
                }
                .padding(.horizontal, 12).padding(.top, 4).padding(.bottom, 48)    // above the logo (14 + 26 high)
                .clearOfScreenCorners()
                // whose view this is
                VStack {
                    Spacer()
                    StratoScanLogo(height: 26, onLight: false).opacity(0.85).padding(.bottom, 14)
                }
                .allowsHitTesting(false)
            }
        }
        // Over the controls, as it always was, and the whole screen's size:
        // its dimmed backdrop covers Close and the prompts, so a tap meant
        // for the panel can't leave Sky view.
        .overlay {
            if let d = sideways {
                GeometryReader { geo in sidewaysPanel(d, in: geo.size) }.ignoresSafeArea()
            }
        }
        .onAppear {
            viewModel.skyOpen = true
            location.start()
            motion.start()
            camera.start { granted in cameraDenied = !granted }
        }
        .onDisappear {
            viewModel.skyOpen = false
            motion.stop()
            camera.stop()
            if viewModel.compass?.onRadar == false { viewModel.compass = nil }
            viewModel.nearMe = [:]
            viewModel.networkPauseOwner = nil
        }
        // Aircraft around the phone, every 15 s, while away and turned on.
        .task(id: nearMeKey) {
            guard nearMeOn, isAway, let me = location.coordinate else { viewModel.nearMe = [:]; viewModel.networkPauseOwner = nil; unanswered = 0; return }
            // one question to the network, not two: see networkPaused. Let go
            // only by the task that holds it: an older one ends after its
            // successor has begun.
            let mine = UUID()
            viewModel.networkPauseOwner = mine
            defer { if viewModel.networkPauseOwner == mine { viewModel.networkPauseOwner = nil } }
            var answered = Date()
            while !Task.isCancelled {
                let look = await NetworkFeed.fetch(around: me)
                if Task.isCancelled { break }
                viewModel.noteNetwork(busy: look.busy)
                unanswered = look.busy || look.aircraft != nil ? 0 : unanswered + 1
                if let list = look.aircraft {
                    answered = Date()
                    NearMeFeed.apply(list, from: me, to: viewModel)
                } else if Date().timeIntervalSince(answered) > RadarViewModel.networkDropInterval {
                    viewModel.nearMe = [:]
                }
                try? await Task.sleep(for: .seconds(look.aircraft == nil ? RadarViewModel.networkSoonInterval : RadarViewModel.networkInterval))
            }
        }
        .sheet(item: Binding(get: { selected.map(SkySelection.init) }, set: { selected = $0?.id })) { sel in
            AircraftDetailView(viewModel: viewModel, location: location, hex: sel.id)
                .preferredColorScheme(.dark)
        }
    }

    /// How far the phone is from the radar, when both are known.
    private var distanceFromRadar: Double? {
        guard let me = location.coordinate, let home = viewModel.home else { return nil }
        return Geo.haversineBearingRange(lat1: home.lat, lon1: home.lon, lat2: me.lat, lon2: me.lon).range
    }
    /// Away from the radar, or with no radar at all: the aircraft around the
    /// phone are then the public network's. Without a radar there was no
    /// distance to be away by, so Sky view opened on an empty sky
    /// (2026-11-15). Not in the demo, whose aircraft are a recording.
    private var isAway: Bool {
        if viewModel.isDemo { return false }
        return !viewModel.hasRadar || (distanceFromRadar ?? 0) > Self.awayNm
    }
    /// Restarts the near-me polling when it is switched, or the phone moves
    /// to a different ~5 km square.
    private var nearMeKey: String {
        guard nearMeOn, isAway, let me = location.coordinate else { return "off" }
        let r = NetworkFeed.rounded(me)
        return "\(r.lat),\(r.lon)"
    }

    private var status: String {
        if !motion.available { return "This phone can't tell which way it's pointing." }
        if location.coordinate == nil {
            if viewModel.hasRadar { return "Aimed from the radar." }
            return location.notComing ? "Location is off for StratoScan." : "Finding where you are…"
        }
        if isAway && nearMeOn {
            if viewModel.networkBusy { return "The public network is busy." }
            // offline, or the service down: not aircraft, over an empty sky
            if unanswered >= 2 && viewModel.nearMe.isEmpty { return "The public network isn't answering." }
            return "Aircraft around you, from \(NetworkCredit.current.name)."
        }
        return "Point the phone at the sky."
    }

    /// An aircraft's details, turned a quarter to read upright with the phone
    /// held sideways. Tap outside it, or the close button, to go back.
    @ViewBuilder
    private func sidewaysPanel(_ d: SidewaysDetail, in size: CGSize) -> some View {
        let close = { withAnimation(.easeOut(duration: 0.2)) { sideways = nil } }
        Color.black.opacity(0.35).onTapGesture(perform: close).transition(.opacity)
        // Turned by UIKit, not .rotationEffect: on a real phone SwiftUI drew
        // the turned panel as a flattened picture and its text came out soft
        // (the photo, already a picture, didn't). A view transform keeps the
        // text drawn at full resolution.
        TurnedHost(angle: d.angle.radians, content:
            VStack(spacing: 0) {
                HStack {
                    Spacer()
                    Button(action: close) {
                        Image(systemName: "xmark.circle.fill").font(.title2).foregroundStyle(.white, .gray.opacity(0.4))
                    }
                    .accessibilityLabel("Close details")
                }
                .padding([.top, .horizontal], 12)
                AircraftDetailView(viewModel: viewModel, location: location, hex: d.hex)
                    .noScrollEdgeBlur()
            }
            .background(Color.black.opacity(0.9))
            .environment(\.colorScheme, .dark)
            .clipShape(RoundedRectangle(cornerRadius: 16)))
        // the screen space it takes, upright; inside, it runs along the long side
        .frame(width: size.width - 24, height: size.height - 100)
        .position(x: size.width / 2, y: size.height / 2)
        .transition(.opacity)
    }

    /// Close and Back to the radar: white on a dark capsule with a light
    /// edge, readable on any sky; larger on a wide screen (the iPhone Duo
    /// unfolded, an iPad), where the old ✕ looked smallest.
    private func controlLabel(_ title: String, systemImage: String) -> some View {
        let wide = sizeClass == .regular
        return Label(title, systemImage: systemImage)
            .font((wide ? Font.title3 : .body).weight(.semibold))
            .padding(.horizontal, wide ? 20 : 16).padding(.vertical, wide ? 13 : 10)
            .background(.black.opacity(0.65), in: Capsule())
            .overlay(Capsule().stroke(.white.opacity(0.4), lineWidth: 1))
            .foregroundStyle(.white)
            .contentShape(Capsule())
            // already large; at the largest text sizes the two would not fit a phone's width
            .dynamicTypeSize(...DynamicTypeSize.accessibility1)
            .lineLimit(1).minimumScaleFactor(0.7)
    }

    private func settingsPrompt(_ text: String, button: String = "Open Settings", action: (() -> Void)? = nil) -> some View {
        HStack {
            Text(text).font(.caption)
            Spacer()
            Button(button) {
                if let action { action() }
                else if let url = URL(string: UIApplication.openSettingsURLString) { UIApplication.shared.open(url) }
            }
            .font(.caption.bold())
        }
        .padding(10).background(.black.opacity(0.7)).clipShape(RoundedRectangle(cornerRadius: 10))
    }

    private var nearMePrompt: some View {
        VStack(spacing: 6) {
            Text(viewModel.hasRadar
                 ? "You're away from your radar. Turn on the public network in Settings to see the aircraft around you here."
                 : "Turn on the public network in Settings to see the aircraft around you here.")
                .font(.caption).multilineTextAlignment(.center)
        }
        .padding(10).background(.black.opacity(0.55)).clipShape(RoundedRectangle(cornerRadius: 10))
        .padding(.horizontal, 24)
    }

    /// The aircraft Sky view shows: the radar's, and around the phone when
    /// that is on. The radar's copy wins when both have one.
    private var shown: [PlaneState] {
        var list = viewModel.planes.values.filter { $0.range <= viewModel.ringNm }
        // At home but reading the radar's public address, which has only what
        // it hears: the rest of the ring is the map's own copy (2026-12-11).
        // Not while Sky view asks for itself: the map's copy stands still
        // then, and hid the fresh one (review, 2026-12-11).
        if viewModel.viaAway && !viewModel.networkPaused { list += viewModel.viewNetwork.values.filter { $0.range <= viewModel.ringNm } }
        let have = Set(list.map(\.hex))
        list += viewModel.nearMe.values.filter { !have.contains($0.hex) }
        return list
    }

    /// Where a point in the sky lands on the screen, or nil when it's behind
    /// the phone. The same projection as the labels: bearing and elevation
    /// from `from`, turned into the phone's axes by its attitude.
    private static func project(lat: Double, lon: Double, altFt: Double, from: Coordinate,
                                m: simd_double3x3, size: CGSize, f: CGFloat) -> CGPoint? {
        let br = Geo.haversineBearingRange(lat1: from.lat, lon1: from.lon, lat2: lat, lon2: lon)
        let el = atan2(altFt * 0.3048, max(br.range * 1852, 1))
        let b = br.bearing * .pi / 180
        let d = m * SIMD3(cos(el) * cos(b), -cos(el) * sin(b), sin(el))
        guard d.z < -0.05 else { return nil }
        return CGPoint(x: size.width / 2 + CGFloat(d.x / -d.z) * f, y: size.height / 2 - CGFloat(d.y / -d.z) * f)
    }

    /// Each aircraft's path across the sky (#40), under the labels: a fading
    /// line through where it has been, and a dotted one along where it's
    /// going for the next minute. For the nearest few and the one tapped
    /// open -- more than that and the sky fills with lines.
    private func tracks(in size: CGSize) -> some View {
        Canvas { ctx, _ in
            guard let from = location.coordinate ?? viewModel.home, let m = motion.deviceFromWorld else { return }
            let f = SkyLens.focalLength(size: size, longFovDegrees: camera.fieldOfView)
            let now = Date()
            let near = shown.compactMap { p -> (PlaneState, Coordinate, Double)? in
                guard let fix = p.estimated(at: now) else { return nil }
                return (p, fix, Geo.haversineBearingRange(lat1: from.lat, lon1: from.lon, lat2: fix.lat, lon2: fix.lon).range)
            }
            .sorted { $0.2 < $1.2 }
            let picked = Set(near.prefix(5).map { $0.0.hex } + [selected, sideways?.hex, focus].compactMap { $0 })
            for (p, fix, _) in near where picked.contains(p.hex) {
                let colour = Palette.classic.altColor(p.alt)
                let fade = p.isNetwork ? 0.5 : 1.0
                let altNow = p.alt == .ground ? 0 : (p.alt.feetValue ?? p.history.last?.altFt ?? 0)
                // where it's been: segment by segment, older ones fainter
                let past = p.history + [PlaneState.Fix(lat: fix.lat, lon: fix.lon, altFt: altNow, at: now)]
                var prev: CGPoint? = nil
                for pt in past {
                    let here = Self.project(lat: pt.lat, lon: pt.lon, altFt: pt.altFt, from: from, m: m, size: size, f: f)
                    if let a = prev, let b = here {
                        let age = now.timeIntervalSince(pt.at)
                        var seg = Path(); seg.move(to: a); seg.addLine(to: b)
                        ctx.stroke(seg, with: .color(colour.opacity(fade * max(0.12, 0.75 * (1 - age / PlaneState.historySeconds)))),
                                   style: StrokeStyle(lineWidth: 2.5, lineCap: .round))
                    }
                    prev = here
                }
                // where it's going: along its track and speed, a minute ahead
                guard let gs = p.speed, gs > 30 else { continue }
                var ahead = Path()
                var started = false
                for k in 0...6 {
                    let nm = gs * Double(k * 10) / 3600
                    let t = p.hdg * .pi / 180
                    let la = fix.lat + nm * cos(t) / 60
                    let lo = fix.lon + nm * sin(t) / (60 * cos(fix.lat * .pi / 180))
                    guard let q = Self.project(lat: la, lon: lo, altFt: altNow, from: from, m: m, size: size, f: f) else { started = false; continue }
                    if started { ahead.addLine(to: q) } else { ahead.move(to: q); started = true }
                }
                ctx.stroke(ahead, with: .color(colour.opacity(fade * 0.6)),
                           style: StrokeStyle(lineWidth: 2, lineCap: .round, dash: [3, 7]))
            }
        }
        .allowsHitTesting(false)
    }

    /// Each aircraft's label where it is on screen; for the nearest few that
    /// are out of view, an arrow at the edge pointing the way to turn.
    private func labels(in size: CGSize) -> some View {
        let from = location.coordinate ?? viewModel.home
        var offscreen: [(PlaneState, CGPoint, Angle, Double)] = []
        // Finding one aircraft: which way across the screen it lies, and how
        // far off the middle of the view, in degrees.
        var guide: (angle: Angle, degreesOff: Double)? = nil
        let placed: [(PlaneState, CGPoint, Double)] = {
            guard let from, let m = motion.deviceFromWorld else { return [] }
            // Portrait, aspect-fill: the screen's height spans the camera's
            // full wide field of view (its long side).
            let f = SkyLens.focalLength(size: size, longFovDegrees: camera.fieldOfView)
            let now = Date()
            return shown.compactMap { p in
                guard let fix = p.estimated(at: now) else { return nil }
                let br = Geo.haversineBearingRange(lat1: from.lat, lon1: from.lon, lat2: fix.lat, lon2: fix.lon)
                let upM = (p.alt.feetValue ?? 0) * 0.3048
                let el = atan2(upM, max(br.range * 1852, 1))
                let b = br.bearing * .pi / 180
                // world: x north, y west, z up (CoreMotion's xTrueNorthZVertical)
                let w = SIMD3(cos(el) * cos(b), -cos(el) * sin(b), sin(el))
                let d = m * w   // device: x right, y up the screen, z out of the screen
                if p.hex == focus {
                    // angle between where the camera looks (-z) and the aircraft
                    let off = acos(max(-1, min(1, -d.z))) * 180 / .pi
                    let ux = CGFloat(d.x), uy = CGFloat(-d.y)
                    if off > 8, hypot(ux, uy) > 0.001 {
                        guide = (.radians(atan2(ux, -uy)), off)
                    }
                }
                let onScreen: CGPoint? = {
                    guard d.z < -0.05 else { return nil }   // the back camera looks along -z
                    let pt = CGPoint(x: size.width / 2 + CGFloat(d.x / -d.z) * f,
                                     y: size.height / 2 - CGFloat(d.y / -d.z) * f)
                    return pt.x > -60 && pt.x < size.width + 60 && pt.y > -60 && pt.y < size.height + 60 ? pt : nil
                }()
                if let pt = onScreen { return (p, pt, br.range) }
                // Out of view: which way across the screen it lies (behind
                // the phone too: the arrow then says which way to turn).
                let ux = CGFloat(d.x), uy = CGFloat(-d.y)
                let len = hypot(ux, uy)
                if len > 0.02 {
                    let margin: CGFloat = 44
                    let t = min((size.width / 2 - margin) / max(abs(ux / len), 0.001),
                                (size.height / 2 - margin) / max(abs(uy / len), 0.001))
                    let edge = CGPoint(x: size.width / 2 + ux / len * t, y: size.height / 2 + uy / len * t)
                    offscreen.append((p, edge, .radians(atan2(ux, -uy)), br.range))
                }
                return nil
            }
        }()
        // only the nearest few, or the edges fill with arrows
        // the focused aircraft always gets its arrow, first
        let arrows = offscreen.sorted { ($0.0.hex == focus ? -1 : $0.3) < ($1.0.hex == focus ? -1 : $1.3) }.prefix(5)
        return ZStack {
            // The way to the aircraft being found: a big arrow from the middle
            // of the view, and how far off it is, gone once it's near the middle.
            if let g = guide {
                VStack(spacing: 6) {
                    Image(systemName: "arrow.up")
                        .font(.system(size: 64, weight: .heavy))
                        .rotationEffect(g.angle - motion.upright)
                    Text("\(Int(g.degreesOff.rounded()))° away")
                        .font(.system(size: 17, weight: .bold, design: .rounded))
                }
                .foregroundStyle(Self.findColour)
                .shadow(color: .black.opacity(0.9), radius: 3)
                .shadow(color: .black.opacity(0.6), radius: 8)
                .rotationEffect(motion.upright)
                .position(x: size.width / 2, y: size.height / 2)
                .allowsHitTesting(false)
                .accessibilityLabel("The aircraft is \(Int(g.degreesOff.rounded())) degrees away; the arrow points to it")
            }
            ForEach(placed, id: \.0.hex) { p, pt, range in
                Button {
                    // Held sideways, the details open sideways too: a panel
                    // turned to face the viewer, as the labels are. Turning
                    // the whole app instead showed it portrait first, then
                    // swung round -- and swung the camera picture with it.
                    if let angle = motion.sidewaysAngle {
                        withAnimation(.easeOut(duration: 0.2)) { sideways = SidewaysDetail(hex: p.hex, angle: angle) }
                    } else {
                        selected = p.hex
                    }
                } label: {
                    // The ring sits on the aircraft; the text hangs below it,
                    // and the pair turns about the ring to stay upright
                    // however the phone is held (the app itself is portrait).
                    ZStack(alignment: .top) {
                        // the aircraft being found: a white double ring
                        if p.hex == focus {
                            Circle().stroke(Self.findColour, lineWidth: 3.5).frame(width: 38, height: 38)
                                .offset(y: -8)      // centered on the aircraft's own ring (11 pt down)
                                .shadow(color: .black.opacity(0.8), radius: 2)
                        }
                        Circle().stroke(Palette.classic.altColor(p.alt), lineWidth: 2).frame(width: 22, height: 22)
                        VStack(spacing: 1) {
                            Text(p.cs).font(.system(size: 14, weight: .bold, design: .monospaced))
                            // What it is, when known: "Boeing 737-900", or
                            // just the code ("P32R") for aircraft around you
                            if let type = p.typeLabel {
                                Text(type).font(.system(size: 11)).lineLimit(1).truncationMode(.tail)
                                    .frame(maxWidth: Self.labelSize.width - 12)
                            }
                            Text("\(PlaneState.altLabel(p.alt)) · \(String(format: "%.1f", range)) nm")
                                .font(.system(size: 11, design: .monospaced))
                        }
                        .fixedSize(horizontal: false, vertical: true)
                        .padding(.horizontal, 6).padding(.vertical, 3)
                        .background(.black.opacity(0.4)).clipShape(RoundedRectangle(cornerRadius: 6))
                        .padding(.top, 26)
                    }
                    .foregroundColor(Palette.classic.altColor(p.alt))
                    .frame(width: Self.labelSize.width, height: Self.labelSize.height, alignment: .top)
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .opacity(p.isNetwork ? 0.65 : 1)
                .rotationEffect(motion.upright, anchor: Self.ringAnchor)
                // put the ring's center, not the frame's, on the aircraft
                .offset(y: Self.labelSize.height / 2 - 11)
                .position(pt)
                .accessibilityLabel("\(p.cs), \(p.typeLabel.map { "\($0), " } ?? "")\(PlaneState.altLabel(p.alt)), \(String(format: "%.1f", range)) nautical miles")
            }
            ForEach(Array(arrows), id: \.0.hex) { p, edge, angle, range in
                Button { selected = p.hex } label: {
                    VStack(spacing: 2) {
                        Image(systemName: "chevron.up")
                            .font(.system(size: 22, weight: .bold))
                            .rotationEffect(angle - motion.upright)
                        Text(p.cs).font(.system(size: 11, weight: .semibold, design: .monospaced))
                        Text(String(format: "%.0f nm", range)).font(.system(size: 10, design: .monospaced))
                    }
                    .foregroundColor(p.hex == focus ? Self.findColour : Palette.classic.altColor(p.alt))
                    .padding(6)
                    .background(.black.opacity(p.hex == focus ? 0.6 : 0.35), in: RoundedRectangle(cornerRadius: 8))
                    .rotationEffect(motion.upright)
                }
                .buttonStyle(.plain)
                .opacity(p.isNetwork ? 0.65 : 1)
                .position(edge)
                .accessibilityLabel("\(p.cs), out of view, \(String(format: "%.0f", range)) nautical miles")
            }
        }
    }
}

private struct SkySelection: Identifiable { let id: String }
private struct SidewaysDetail: Equatable { let hex: String; let angle: Angle }

private extension View {
    /// iOS 26 blurs scrolling content where it meets a bar or the edge of the
    /// screen. In the turned panel there is no bar, and that blur lay over
    /// the top of the details: text and photo went soft as they scrolled up.
    @ViewBuilder func noScrollEdgeBlur() -> some View {
        if #available(iOS 26, *) {
            scrollEdgeEffectHidden(true, for: .all)
        } else {
            self
        }
    }
}

/// Shows SwiftUI content turned a quarter, by giving it the swapped bounds
/// and a UIKit transform.
private struct TurnedHost<Content: View>: UIViewControllerRepresentable {
    let angle: Double
    let content: Content

    func makeUIViewController(context: Context) -> TurnedController<Content> {
        TurnedController(root: content, angle: angle)
    }
    func updateUIViewController(_ vc: TurnedController<Content>, context: Context) {
        vc.host.rootView = content
    }
}

private final class TurnedController<Content: View>: UIViewController {
    let host: UIHostingController<Content>
    private let angle: CGFloat

    init(root: Content, angle: Double) {
        host = UIHostingController(rootView: root)
        self.angle = angle
        super.init(nibName: nil, bundle: nil)
    }
    required init?(coder: NSCoder) { fatalError("not used") }

    override func viewDidLoad() {
        super.viewDidLoad()
        view.backgroundColor = .clear
        host.view.backgroundColor = .clear
        host.safeAreaRegions = []   // the phone's safe areas are the wrong way round in here
        addChild(host)
        view.addSubview(host.view)
        host.didMove(toParent: self)
    }

    override func viewDidLayoutSubviews() {
        super.viewDidLayoutSubviews()
        let b = view.bounds
        host.view.transform = .identity
        host.view.bounds = CGRect(x: 0, y: 0, width: b.height, height: b.width)
        host.view.center = CGPoint(x: b.midX, y: b.midY)
        host.view.transform = CGAffineTransform(rotationAngle: angle)
    }
}


/// Sky view's copy of the network's aircraft around the phone (the fetch is
/// Shared/NetworkFeed.swift, used by the radar view too).
enum NearMeFeed {
    @MainActor
    static func apply(_ list: [NetworkFeed.Item], from me: Coordinate, to vm: RadarViewModel) {
        var next: [String: PlaneState] = [:]
        for item in list {
            let raw = item.raw
            guard let n = NormalizedAircraft.normalize(raw, home: me, trustPrecomputed: false) else { continue }
            let p = vm.nearMe[raw.hex] ?? PlaneState(hex: raw.hex, from: n, reportedAt: item.reportedAt)
            p.apply(n, reportedAt: item.reportedAt)
            if let r = item.extra.r { p.reg = r }
            if let t = item.extra.t { p.typeLabel = t }
            next[raw.hex] = p
        }
        vm.nearMe = next
    }
}

/// Which way the phone points, 30 times a second.
@MainActor
final class SkyMotion: ObservableObject {
    /// Turns a direction in the world (north, west, up) into the phone's own
    /// axes (right, up the screen, out of the screen).
    @Published private(set) var deviceFromWorld: simd_double3x3?
    /// How far to turn a label so it reads upright, however the phone is held.
    @Published private(set) var upright: Angle = .zero
    private let manager = CMMotionManager()
    var available: Bool { manager.isDeviceMotionAvailable }
    /// Which way round CoreMotion's matrix goes, settled from gravity (below).
    private var transposed: Bool?
    /// Gravity across the screen, last reading.
    private var lastGravity = SIMD2<Double>(0, -1)

    /// When the phone is held sideways, the quarter turn that makes a panel
    /// read upright: gravity toward the phone's right edge means it has been
    /// turned clockwise, so the panel turns back the other way.
    var sidewaysAngle: Angle? {
        if lastGravity.x > 0.6 { return .degrees(-90) }
        if lastGravity.x < -0.6 { return .degrees(90) }
        return nil
    }

    func start() {
        guard manager.isDeviceMotionAvailable, !manager.isDeviceMotionActive else { return }
        let frames = CMMotionManager.availableAttitudeReferenceFrames()
        let frame: CMAttitudeReferenceFrame = frames.contains(.xTrueNorthZVertical) ? .xTrueNorthZVertical : .xMagneticNorthZVertical
        manager.deviceMotionUpdateInterval = 1.0 / 30
        manager.startDeviceMotionUpdates(using: frame, to: .main) { [weak self] motion, _ in
            guard let self, let motion else { return }
            self.update(motion)
        }
    }

    func stop() {
        manager.stopDeviceMotionUpdates()
        #if compiler(>=6.4)      // Xcode 27; GitHub's security scan builds with 26 (#228)
        if #available(iOS 27.0, *) { manager.deviceMotionBody = nil }   // it holds the view
        #endif
    }

    /// Measure from Sky view's own screen (#101, BodyAnchor): on iOS 27 the
    /// axes then follow that screen, so the projection's "right" and "up the
    /// screen" hold on the iPhone Duo unfolded and turned sideways too.
    func measure(from view: UIView) {
        #if compiler(>=6.4)      // Xcode 27; GitHub's security scan builds with 26 (#228)
        guard #available(iOS 27.0, *) else { return }
        guard manager.deviceMotionBody !== view else { return }
        manager.deviceMotionBody = view
        // Gravity settles the matrix's direction again in the new axes.
        transposed = nil
        #endif
    }

    private func update(_ motion: CMDeviceMotion) {
        let r = motion.attitude.rotationMatrix
        let a = simd_double3x3(rows: [SIMD3(r.m11, r.m12, r.m13), SIMD3(r.m21, r.m22, r.m23), SIMD3(r.m31, r.m32, r.m33)])
        // Whether this matrix takes world to device or device to world is easy
        // to get backwards and can't be tested off a real phone, so the phone
        // settles it: gravity, measured in the phone's own axes, must equal
        // "down" in the world turned by the right one. Only decidable while
        // the phone is tilted -- flat, both agree -- so it is fixed the first
        // time they clearly differ, and the usual reading is assumed till then.
        let g = SIMD3(motion.gravity.x, motion.gravity.y, motion.gravity.z)
        let down = SIMD3<Double>(0, 0, -1)
        let errA = simd_length(a * down - g), errB = simd_length(a.transpose * down - g)
        if transposed == nil, abs(errA - errB) > 0.5 { transposed = errB < errA }
        deviceFromWorld = (transposed ?? false) ? a.transpose : a

        // Upright on screen is against gravity's pull across the screen. Held
        // almost flat (pointing straight up) that pull is too small to say,
        // so the last angle stands.
        lastGravity = SIMD2(g.x, g.y)
        if hypot(g.x, g.y) > 0.3 {
            upright = .radians(atan2(-g.x, -g.y))
        }
    }
}

/// The back camera, as a picture only.
///
/// Every change to the session happens on one serial queue, as Apple asks:
/// opening Sky view from an aircraft's details ("Find in the sky") started it
/// twice at once, and two threads adding the camera input together crashed
/// the app (AVCaptureSession addInput: exception, 2026-10-01).
final class SkyCamera: ObservableObject {
    let session = AVCaptureSession()
    /// The camera in use, once it is in the session: the preview needs it to
    /// keep the picture upright (#101).
    @MainActor @Published private(set) var device: AVCaptureDevice?
    /// The camera's field of view across its long side, in degrees.
    private(set) var fieldOfView: Double = 65
    private let queue = DispatchQueue(label: "stratoscan.sky.camera")

    func start(_ done: @escaping @MainActor (Bool) -> Void) {
        AVCaptureDevice.requestAccess(for: .video) { granted in
            Task { @MainActor in done(granted) }
            guard granted else { return }
            self.queue.async { [self] in
                if session.inputs.isEmpty,
                   let cam = AVCaptureDevice.default(.builtInWideAngleCamera, for: .video, position: .back),
                   let input = try? AVCaptureDeviceInput(device: cam), session.canAddInput(input) {
                    session.beginConfiguration()
                    session.sessionPreset = .high
                    session.addInput(input)
                    session.commitConfiguration()
                    fieldOfView = Double(cam.activeFormat.videoFieldOfView)
                    Task { @MainActor in self.device = cam }
                }
                if !session.isRunning { session.startRunning() }
            }
        }
    }

    func stop() {
        queue.async { [session] in if session.isRunning { session.stopRunning() } }
    }
}

private struct CameraPreview: UIViewRepresentable {
    let session: AVCaptureSession
    let device: AVCaptureDevice?

    /// Keeps the picture upright on the screen (#101). The app is portrait on
    /// iPhones, but the iPhone Duo's inner display turns with the phone anyway,
    /// and a picture left at portrait would lie on its side. Apple's rotation
    /// coordinator knows how the camera sits against whichever display shows
    /// the picture, so nothing here assumes a phone's shape; it reports every
    /// turn, half turns included, which a change of size alone would miss.
    final class PreviewView: UIView {
        override class var layerClass: AnyClass { AVCaptureVideoPreviewLayer.self }
        var preview: AVCaptureVideoPreviewLayer { layer as! AVCaptureVideoPreviewLayer }
        private var coordinator: AVCaptureDevice.RotationCoordinator?
        private var watch: NSKeyValueObservation?

        func follow(_ device: AVCaptureDevice) {
            guard coordinator?.device !== device else { return }
            let c = AVCaptureDevice.RotationCoordinator(device: device, previewLayer: preview)
            coordinator = c
            watch = c.observe(\.videoRotationAngleForHorizonLevelPreview, options: [.initial, .new]) { [weak self] _, _ in
                DispatchQueue.main.async { self?.applyAngle() }
            }
        }

        /// Also on layout: the preview's connection exists only once the
        /// camera is in the session.
        override func layoutSubviews() {
            super.layoutSubviews()
            applyAngle()
        }

        private func applyAngle() {
            guard let c = coordinator, let connection = preview.connection else { return }
            let angle = c.videoRotationAngleForHorizonLevelPreview
            if connection.isVideoRotationAngleSupported(angle), connection.videoRotationAngle != angle {
                connection.videoRotationAngle = angle
            }
        }
    }

    func makeUIView(context: Context) -> PreviewView {
        let v = PreviewView()
        v.preview.session = session
        v.preview.videoGravity = .resizeAspectFill
        return v
    }

    func updateUIView(_ uiView: PreviewView, context: Context) {
        if let device { uiView.follow(device) }
    }
}
