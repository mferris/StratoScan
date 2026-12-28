import ActivityKit
import SwiftUI
import WidgetKit

/// The lock-screen card and Dynamic Island for an approaching aircraft. The
/// countdown runs on the phone (Text timerInterval), so the relay only has
/// to start and end it.
struct ApproachLiveActivity: Widget {
    private let teal = Color(red: 0.31, green: 0.84, blue: 0.78)
    // The card is always drawn on its own dark tint, so its quieter text is
    // a fixed light color: .secondary follows the system appearance and goes
    // dark gray on this card in light mode, too faint to read.
    private let dim = Color.white.opacity(0.75)

    var body: some WidgetConfiguration {
        // On iOS 18, the small family also puts it in the Apple Watch's Smart
        // Stack (roadmap 3.2): watchOS mirrors the phone's Live Activity. On
        // iOS 26 the same small layout is what CarPlay shows (roadmap 2.20),
        // so it is written to be read at a glance: who, and how long.
        if #available(iOS 18.0, *) {
            return configuration.supplementalActivityFamilies([.small])
        } else {
            return configuration
        }
    }

    private var configuration: ActivityConfiguration<ApproachAttributes> {
        ActivityConfiguration(for: ApproachAttributes.self) { context in
            ActivityCard(full: lockScreen(context), small: small(context))
                .activityBackgroundTint(Color.black.opacity(0.85))
                .activitySystemActionForegroundColor(teal)
        } dynamicIsland: { context in
            DynamicIsland {
                DynamicIslandExpandedRegion(.leading) {
                    Label(context.attributes.callsign, systemImage: icon(context.attributes))
                        .font(.headline).lineLimit(1)
                }
                DynamicIslandExpandedRegion(.trailing) {
                    countdown(context).font(.title3.monospacedDigit()).foregroundColor(teal)
                }
                DynamicIslandExpandedRegion(.bottom) {
                    // where it's from and going gets its own line (#267); the
                    // reason is the least news
                    VStack(alignment: .leading, spacing: 2) {
                        routeLine(context.attributes)
                        Text([context.attributes.type, detail(context)].filter { !$0.isEmpty }.joined(separator: " · "))
                            .font(.caption).foregroundColor(dim).lineLimit(1)
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                }
            } compactLeading: {
                Image(systemName: icon(context.attributes)).foregroundColor(teal)
            } compactTrailing: {
                countdown(context).monospacedDigit().frame(maxWidth: 44)
            } minimal: {
                Image(systemName: icon(context.attributes)).foregroundColor(teal)
            }
        }
    }

    private func icon(_ a: ApproachAttributes) -> String {
        a.reason == "Helicopter" ? "fanblades.fill" : "airplane"
    }

    @ViewBuilder
    private func countdown(_ context: ActivityViewContext<ApproachAttributes>) -> some View {
        if context.state.passed || context.state.eta <= .now {
            Text("Overhead")
        } else {
            Text(timerInterval: Date.now...context.state.eta, countsDown: true)
        }
    }

    /// Where it's from and going, when known (#225), across the whole card:
    /// sharing a line with the type, its end was cut off (#267).
    @ViewBuilder
    private func routeLine(_ a: ApproachAttributes) -> some View {
        if let route = a.route, !route.isEmpty {
            Text(route).font(.subheadline.weight(.semibold)).foregroundColor(.white)
                .lineLimit(1).minimumScaleFactor(0.7)
        }
    }

    /// The line under the callsign: type · who flies it. The relay's
    /// operator when it sent one, else the airline the callsign names. Only
    /// the airline in a public build: an operator can be a person (#125).
    private func identity(_ a: ApproachAttributes) -> String {
        var parts = [a.type].filter { !$0.isEmpty }
        if !PublicBuild.isOn, let op = a.`operator`, !op.isEmpty { parts.append(op) }
        else if let airline = AirlineLogos.airline(forCallsign: a.callsign) { parts.append(airline.name) }
        return parts.joined(separator: " · ")
    }

    /// Why it's on the card and where it is. The type is on the line above
    /// (or leads the island's line), so it isn't repeated here.
    private func detail(_ context: ActivityViewContext<ApproachAttributes>) -> String {
        var parts = [context.attributes.reason]
        if let ft = context.state.altFt { parts.append("\(ft.formatted()) ft") }
        // dir is where the aircraft IS, seen from the radar; from/to are
        // which way it's traveling. "from the N" used to read as the latter.
        if let dir = context.state.dir { parts.append("\(dir) of the radar") }
        if context.attributes.about == "you" { parts.append("near you") }
        if let f = context.state.from, let t = context.state.to { parts.append("coming from the \(f), heading \(t)") }
        return parts.filter { !$0.isEmpty }.joined(separator: " · ")
    }

    /// A small north-up dial (widgets can't read the compass): a dot where the
    /// aircraft is, seen from the radar, and an arrow the way it's going.
    @ViewBuilder
    private func dial(_ context: ActivityViewContext<ApproachAttributes>) -> some View {
        let points = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"]
        let pos = context.state.dir.flatMap { points.firstIndex(of: $0) }.map { Double($0) * 45 }
        ZStack {
            Circle().stroke(teal.opacity(0.5), lineWidth: 1.5)
            Text("N").font(.system(size: 7, weight: .bold)).foregroundColor(teal).offset(y: -13)
            if let pos {
                Circle().fill(Color.white).frame(width: 5, height: 5)
                    .offset(y: -12).rotationEffect(.degrees(pos))
            }
            if let trk = context.state.trk {
                Image(systemName: "arrow.up").font(.system(size: 12, weight: .bold))
                    .foregroundColor(teal).rotationEffect(.degrees(Double(trk)))
            }
        }
        .frame(width: 34, height: 34)
    }

    /// The Watch's Smart Stack, and anywhere else space is short.
    private func small(_ context: ActivityViewContext<ApproachAttributes>) -> some View {
        HStack(spacing: 8) {
            if context.state.trk != nil { dial(context) } else {
                Image(systemName: icon(context.attributes)).foregroundColor(teal)
            }
            VStack(alignment: .leading, spacing: 1) {
                Text(context.attributes.callsign).font(.headline).lineLimit(1)
                // the number that matters, big enough to take in with a glance
                countdown(context).font(.title3.weight(.semibold).monospacedDigit()).foregroundColor(teal)
                    .minimumScaleFactor(0.7).lineLimit(1)
            }
        }
        .foregroundColor(.white)
    }

    private func lockScreen(_ context: ActivityViewContext<ApproachAttributes>) -> some View {
        // 6, not 8: with the route's line it stays within the 160 points the
        // lock screen allows
        VStack(alignment: .leading, spacing: 6) {
            // whose card this is, small: the lock screen doesn't say
            HStack(spacing: 5) {
                StratoScanMark(small: true).frame(width: 13, height: 13)
                Text("STRATOSCAN").font(.system(size: 10, weight: .semibold, design: .monospaced))
                    .foregroundColor(dim)
            }
            approachRow(context)
            routeLine(context.attributes)
        }
        .foregroundColor(.white)
    }

    private func approachRow(_ context: ActivityViewContext<ApproachAttributes>) -> some View {
        HStack(spacing: 14) {
            if context.state.trk != nil {
                dial(context)
            } else {
                Image(systemName: icon(context.attributes))
                    .font(.title2).foregroundColor(teal)
            }
            VStack(alignment: .leading, spacing: 3) {
                Text(context.attributes.callsign).font(.headline)
                if !identity(context.attributes).isEmpty {
                    Text(identity(context.attributes)).font(.subheadline).foregroundColor(.white).lineLimit(1)
                }
                Text(detail(context)).font(.caption).foregroundColor(dim).lineLimit(2)
            }
            Spacer()
            VStack(alignment: .trailing, spacing: 2) {
                countdown(context).font(.title2.monospacedDigit()).foregroundColor(teal)
                Text(context.state.passed ? "passed" : "to overhead").font(.caption2).foregroundColor(dim)
            }
        }
    }
}

/// Picks the full card or the small one by the family being drawn. The
/// family is only known from iOS 18, which is also when the small one exists.
struct ActivityCard<Full: View, Small: View>: View {
    let full: Full
    let small: Small

    var body: some View {
        if #available(iOS 18.0, *) {
            FamilyAware(full: full, small: small)
        } else {
            full.padding(16)
        }
    }
}

@available(iOS 18.0, *)
private struct FamilyAware<Full: View, Small: View>: View {
    let full: Full
    let small: Small
    @Environment(\.activityFamily) private var family

    var body: some View {
        if family == .small { small.padding(8) } else { full.padding(16) }
    }
}
