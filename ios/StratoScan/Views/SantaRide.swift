import SwiftUI

/// Santa on the map: where he is, a second at a time, and whether the view
/// rides along with him. Apart from the aircraft: he is in no count, logbook
/// or alert, and the network is not asked about the places he passes.
@MainActor
final class SantaRide: ObservableObject {
    /// The Settings switch, for this Christmas only: on again every year.
    static var enabledKey: String { Santa.switchKey(Date()) }
    /// Nil out of season, or switched off in Settings.
    @Published private(set) var fix: Santa.Fix?
    @Published private(set) var riding = false
    /// Where he is on the screen, for a tap.
    var rect: CGRect?
    private(set) var ownArrival: Date?
    private var route: Santa?
    private var stops: [Santa.Stop] = []
    private var year = 0
    static let rangeNm = 150.0

    func run(_ model: RadarViewModel) async {
        while !Task.isCancelled {
            tick(model)
            try? await Task.sleep(for: .seconds(fix == nil ? 30 : 1))
        }
    }

    func tick(_ model: RadarViewModel, now: Date = Date()) {
        guard Santa.inSeason(now), UserDefaults.standard.object(forKey: Santa.switchKey(now)) as? Bool ?? true else {
            leave(model)
            if fix != nil { fix = nil; rect = nil }
            return
        }
        plan(model, now: now)
        let f = route?.fix(now)
        if f != fix { fix = f }
        guard riding, let at = f?.at else { return }
        // Something else has the view: RESET VIEW, the arrow, a follow, a place gone to
        if model.panCentre == nil || !model.ridingSanta { leave(model); return }
        if model.panCentre != at { model.panCentre = at }
    }

    /// The route, made again only when one of the person's places is another
    /// one: a phone being driven about does not shift it at every step.
    private func plan(_ model: RadarViewModel, now: Date) {
        let day = Santa.christmas(now)
        let own = Santa.own(phone: model.me, radar: model.hasRadar && !model.isDemo ? model.home : nil,
                            zone: TimeZone.current.secondsFromGMT(for: day))
        let y = Calendar.current.component(.year, from: now)
        let same = y == year && own.count == stops.count && zip(own, stops).allSatisfy {
            $0.name == $1.name && $0.zone == $1.zone && Santa.nm($0.at, $1.at) < 3
        }
        guard route == nil || !same else { return }
        stops = own
        year = y
        let r = Santa(now: now, own: own)
        route = r
        ownArrival = r.ownArrival
    }

    func ride(_ model: RadarViewModel) {
        guard let fix else { return }
        model.pan(to: fix.at)       // off the followed aircraft and the phone
        guard model.panCentre != nil else { return }
        riding = true
        model.ridingSanta = true
        model.setRange(Self.rangeNm)
    }
    /// The view is the person's again, where it is.
    func leave(_ model: RadarViewModel) {
        if riding { riding = false }
        model.ridingSanta = false
    }
}

/// "Track Santa", and while riding along, where he is going next.
struct SantaChip: View {
    @ObservedObject var santa: SantaRide
    @ObservedObject var viewModel: RadarViewModel
    var ui: CGFloat = 1
    private var red: Color { Color(hex: "#ff6b6b") }

    var body: some View {
        if let f = santa.fix {
            HStack(spacing: 0) {
                Button { santa.ride(viewModel) } label: {
                    VStack(spacing: 2) {
                        Text(santa.riding ? "🎅 " + Self.words(f) : "🎅 TRACK SANTA")
                            .font(.system(size: 12 * ui, weight: .semibold, design: .monospaced)).tracking(1)
                        if santa.riding, let line = Self.forYou(santa.ownArrival, now: Date()) {
                            Text(line).font(.system(size: 11 * ui))
                        }
                    }
                    .lineLimit(1).minimumScaleFactor(0.65)
                    .padding(.horizontal, 14 * ui)
                    .frame(minHeight: 40 * ui)
                    .contentShape(Rectangle())
                }
                .accessibilityLabel(santa.riding ? "Santa. " + Self.words(f).lowercased() : "Track Santa")
                if santa.riding {
                    Button { santa.leave(viewModel); viewModel.resetView() } label: {
                        Image(systemName: "xmark")
                            .font(.system(size: 12 * ui, weight: .bold))
                            .frame(minWidth: 40 * ui, minHeight: 40 * ui)
                            .contentShape(Rectangle())
                    }
                    .accessibilityLabel("Stop tracking Santa")
                }
            }
            .buttonStyle(.plain)
            .foregroundColor(red)
            .background(red.opacity(0.14), in: Capsule())
            .background(Palette.current.bg.opacity(0.88), in: Capsule())
            .overlay(Capsule().stroke(red.opacity(0.75), lineWidth: 1.2))
            .padding(.horizontal, 16)
        }
    }

    static func words(_ f: Santa.Fix) -> String {
        switch f.phase {
        case .waiting: return "LOADING THE SLEIGH"
        case .home: return "HOME AGAIN. MERRY CHRISTMAS!"
        case .delivering: return "AT \(f.place ?? "") · NEXT \(f.next ?? "")"
        case .flying: return "NEXT STOP \(f.next ?? "")"
        }
    }
    static func forYou(_ at: Date?, now: Date) -> String? {
        guard let at else { return nil }
        return now < at ? "Reaches you about \(at.formatted(date: .omitted, time: .shortened)). Be asleep!" : "He has been to see you!"
    }
}

extension RadarView {
    /// The sleigh, his trail and his tag.
    func drawSanta(_ context: inout GraphicsContext, _ f: Santa.Fix, now: Date, still: Bool, onScreen: CGRect, at place: (Coordinate) -> CGPoint) {
        santa.rect = nil
        let at = place(f.at)
        let s = uiScale
        for (i, c) in f.trail.enumerated().dropFirst() {
            let p = place(c)
            guard onScreen.contains(p) else { continue }
            let fade = 1 - Double(i) / Double(f.trail.count)
            let twinkle = still ? 1 : 0.6 + 0.4 * sin(now.timeIntervalSinceReferenceDate * 3 + Double(i))
            let r = CGFloat(1 + 2 * fade) * s
            context.fill(Path(ellipseIn: CGRect(x: p.x - r, y: p.y - r, width: 2 * r, height: 2 * r)),
                         with: .color(Color(hex: "#ffe08a").opacity(fade * twinkle)))
        }
        guard onScreen.contains(at) else { return }
        // the reindeer face left, west, the way he mostly goes
        let nose = still ? 1 : 0.65 + 0.35 * sin(now.timeIntervalSinceReferenceDate * 4)
        context.drawLayer { ctx in
            ctx.translateBy(x: at.x, y: at.y)
            ctx.scaleBy(x: f.eastward ? -s : s, y: s)
            ctx.draw(Text("🎅").font(.system(size: 17)), at: CGPoint(x: 25, y: -11))
            ctx.draw(Text("🛷").font(.system(size: 24)), at: CGPoint(x: 24, y: 2))
            ctx.draw(Text("🦌").font(.system(size: 21)), at: CGPoint(x: -2, y: 0))
            ctx.draw(Text("🦌").font(.system(size: 21)), at: CGPoint(x: -24, y: 0))
            ctx.addFilter(.shadow(color: .red, radius: 6))
            ctx.fill(Path(ellipseIn: CGRect(x: -37, y: -6, width: 5, height: 5)), with: .color(.red.opacity(nose)))
        }
        let detail: String
        switch f.phase {
        case .flying: detail = "\(Santa.feet.formatted())FT \(Int(f.knots).formatted())KT"
        case .delivering: detail = "DELIVERING"
        case .waiting, .home: detail = "NORTH POLE"
        }
        let tag = context.resolve(Text("SANTA\n\(detail)").font(.system(size: 11 * s, weight: .bold, design: .monospaced)).foregroundColor(Color(hex: "#ff6b6b")))
        let size = tag.measure(in: CGSize(width: 240, height: 60))
        let box = CGRect(x: at.x - size.width / 2 - 5, y: at.y + 18 * s, width: size.width + 10, height: size.height + 4)
        context.fill(Path(roundedRect: box, cornerRadius: 3), with: .color(Palette.current.panel))
        context.draw(tag, at: CGPoint(x: box.midX, y: box.midY), anchor: .center)
        santa.rect = CGRect(x: at.x - 40 * s, y: at.y - 24 * s, width: 80 * s, height: 44 * s).union(box)
    }
}
