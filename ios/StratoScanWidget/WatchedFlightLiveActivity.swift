import ActivityKit
import SwiftUI
import WidgetKit

/// The Lock Screen card and Dynamic Island for a flight in the list (#172).
/// The countdown and the bar run by themselves; past the landing time, or
/// long after the app last had the flight, the card is stale and says so.
struct WatchedFlightLiveActivity: Widget {
    private typealias Context = ActivityViewContext<WatchedFlightAttributes>
    private let teal = Color(red: 0.31, green: 0.84, blue: 0.78)
    // fixed, as on the approach card: .secondary goes dark on the dark tint
    private let dim = Color.white.opacity(0.75)

    var body: some WidgetConfiguration {
        if #available(iOS 18.0, *) {
            return configuration.supplementalActivityFamilies([.small])
        } else {
            return configuration
        }
    }

    private var configuration: ActivityConfiguration<WatchedFlightAttributes> {
        ActivityConfiguration(for: WatchedFlightAttributes.self) { context in
            ActivityCard(full: card(context), small: small(context))
                .activityBackgroundTint(Color.black.opacity(0.85))
                .activitySystemActionForegroundColor(teal)
        } dynamicIsland: { context in
            DynamicIsland {
                DynamicIslandExpandedRegion(.leading) {
                    Label(context.state.name, systemImage: icon(context)).font(.headline).lineLimit(1)
                }
                DynamicIslandExpandedRegion(.trailing) {
                    big(context).font(.title3.monospacedDigit()).foregroundColor(teal)
                }
                DynamicIslandExpandedRegion(.bottom) {
                    VStack(alignment: .leading, spacing: 4) {
                        bar(context)
                        Text(line(context)).font(.caption).foregroundColor(dim).lineLimit(1)
                    }
                }
            } compactLeading: {
                Image(systemName: icon(context)).foregroundColor(teal)
            } compactTrailing: {
                big(context).monospacedDigit().frame(maxWidth: 56).minimumScaleFactor(0.7).lineLimit(1)
            } minimal: {
                Image(systemName: icon(context)).foregroundColor(teal)
            }
        }
    }

    private func icon(_ c: Context) -> String { [.landed, .ground, .approach].contains(c.state.phase) ? "airplane.arrival" : "airplane" }

    private func inAir(_ c: Context) -> Bool { c.state.phase == .flying || c.state.phase == .approach }

    /// The landing time to count down to, while there is one still ahead.
    private func ahead(_ c: Context) -> Date? {
        guard inAir(c), let eta = c.state.eta, eta > .now else { return nil }
        return eta
    }

    @ViewBuilder private func big(_ c: Context) -> some View {
        if let eta = ahead(c) {
            Text(timerInterval: min(Date.now, eta)...eta, countsDown: true).multilineTextAlignment(.trailing)
        } else {
            Text(word(c))
        }
    }

    private func word(_ c: Context) -> String {
        switch c.state.phase {
        case .landed: return c.state.estimated ? "Landed?" : "Landed"
        case .ground: return "On ground"
        case .lost: return "Lost"
        case .ended: return "Ended"
        case .flying, .approach: return c.state.eta == nil ? "In the air" : "Due"
        }
    }

    private func clock(_ d: Date) -> String { d.formatted(date: .omitted, time: .shortened) }

    /// The small line: when it lands, and how old that is.
    private func line(_ c: Context) -> String {
        let at = clock(c.state.at)
        switch c.state.phase {
        case .landed: return (c.state.estimated ? "Probably landed" : "Landed") + " about \(at)"
        case .ended: return "No longer tracked"
        case .ground where !c.isStale: return c.state.destination.map { "On the ground, not at \($0)" } ?? "On the ground"
        case .lost where !c.isStale: return "Still looking, last heard \(at)"
        case .ground, .lost, .flying, .approach: break
        }
        if c.isStale { return "Last heard \(at). Open StratoScan for the latest" }
        guard let eta = c.state.eta else { return "Landing time not known, last heard \(at)" }
        return (eta <= .now ? "Due" : "Lands") + " about \(clock(eta)), last heard \(at)"
    }

    @ViewBuilder private func bar(_ c: Context) -> some View {
        if let eta = ahead(c), let start = c.state.start, start < eta {
            ProgressView(timerInterval: start...eta, countsDown: false, label: { EmptyView() }, currentValueLabel: { EmptyView() })
                .tint(teal)
        }
    }

    private func card(_ c: Context) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 5) {
                StratoScanMark(small: true).frame(width: 13, height: 13)
                Text("STRATOSCAN").font(.system(size: 10, weight: .semibold, design: .monospaced)).foregroundColor(dim)
            }
            HStack(alignment: .firstTextBaseline) {
                VStack(alignment: .leading, spacing: 2) {
                    Text(c.state.name).font(.headline).lineLimit(1)
                    if !c.state.route.isEmpty { Text(c.state.route).font(.subheadline).lineLimit(1) }
                }
                Spacer()
                big(c).font(.title2.monospacedDigit()).foregroundColor(teal).lineLimit(1)
            }
            bar(c)
            Text(line(c)).font(.caption).foregroundColor(dim).lineLimit(2)
        }
        .foregroundColor(.white)
    }

    /// The Watch's Smart Stack and CarPlay.
    private func small(_ c: Context) -> some View {
        HStack(spacing: 8) {
            Image(systemName: icon(c)).foregroundColor(teal)
            VStack(alignment: .leading, spacing: 1) {
                Text(c.state.name).font(.headline).lineLimit(1)
                big(c).font(.title3.weight(.semibold).monospacedDigit()).foregroundColor(teal)
                    .minimumScaleFactor(0.7).lineLimit(1)
            }
        }
        .foregroundColor(.white)
    }
}
