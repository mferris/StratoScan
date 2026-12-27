import ActivityKit
import Foundation

/// Starts, updates and ends the Lock Screen cards of flights in the list
/// (#172). Only the person starts one. Everything stays on the phone.
@MainActor
final class FlightCards: ObservableObject {
    static let shared = FlightCards()
    private typealias Card = Activity<WatchedFlightAttributes>

    enum Refusal { case off, tooMany }

    /// The flights with a card now.
    @Published private(set) var on: Set<UUID> = []
    /// iOS would not show this flight's card, and why.
    @Published private(set) var refused: [UUID: Refusal] = [:]

    private static func isLive(_ a: Card) -> Bool { a.activityState == .active || a.activityState == .stale }
    private static func cards(_ id: UUID) -> [Card] { Card.activities.filter { $0.attributes.watch == id.uuidString } }

    func start(_ w: Watch, now: Int = WatchList.now()) {
        guard FlightCard.offered(w), !Self.cards(w.id).contains(where: Self.isLive), let say = Self.say(w, now: now) else { return }
        // one that iOS ended may still be on the Lock Screen
        let old = Self.cards(w.id)
        guard request(w.id, say) else { return }
        for a in old { Self.dismiss(a) }
    }

    func stop(_ id: UUID) {
        Self.cards(id).forEach(Self.dismiss)
        on.remove(id)
        refused[id] = nil
    }

    /// Every card against its flight as it is now. `current` gives the
    /// flight as the tracker has it, or nothing when it left the list.
    func look(now: Int = WatchList.now(), current: (UUID) -> Watch?) {
        var still: Set<UUID> = []
        for a in Card.activities where a.activityState != .dismissed {
            let live = Self.isLive(a)
            guard let id = UUID(uuidString: a.attributes.watch), let w = current(id), let say = Self.say(w, now: now) else {
                Self.dismiss(a)
                continue
            }
            if !live {
                // The app ended it, and it goes by itself; or iOS did, eight
                // hours on, with the flight still going: a new one takes over.
                let said = a.content.state.phase
                if said != .landed, said != .ended, !say.over,
                   Self.cards(id).contains(where: Self.isLive) || request(id, say) {
                    Self.dismiss(a)
                    still.insert(id)
                }
                continue
            }
            if say.over {
                let until = Date(timeIntervalSince1970: Double(now) + FlightCard.landedKeepS)
                Task { await a.end(Self.content(say), dismissalPolicy: .after(until)) }
                continue
            }
            still.insert(id)
            if FlightCard.changed(Self.said(a.content.state), say) { Task { await a.update(Self.content(say)) } }
        }
        if on != still { on = still }
    }

    private func request(_ id: UUID, _ say: FlightCard.Say) -> Bool {
        do {
            _ = try Card.request(attributes: WatchedFlightAttributes(watch: id.uuidString), content: Self.content(say), pushType: nil)
            refused[id] = nil
            on.insert(id)
            return true
        } catch {
            refused[id] = (error as? ActivityAuthorizationError) == .denied ? .off : .tooMany
            return false
        }
    }

    private static func dismiss(_ a: Card) { Task { await a.end(nil, dismissalPolicy: .immediate) } }

    private static func say(_ w: Watch, now: Int) -> FlightCard.Say? {
        let m = w.matched
        let left = m?.last.flatMap { WatchTracker.shownEta(last: $0, origin: m?.originPos, destination: m?.destinationPos) }
        return FlightCard.say(w, name: WatchWords.name(w), left: left, now: now)
    }

    private static func content(_ s: FlightCard.Say) -> ActivityContent<WatchedFlightAttributes.ContentState> {
        let state = WatchedFlightAttributes.ContentState(
            phase: .init(rawValue: s.phase.rawValue) ?? .flying, name: s.name, origin: s.origin, destination: s.destination,
            etaUnix: s.eta, startUnix: s.start, estimated: s.estimated, atUnix: s.at, saidUnix: s.said)
        return ActivityContent(state: state, staleDate: s.over ? nil : Date(timeIntervalSince1970: FlightCard.stale(s)))
    }

    private static func said(_ c: WatchedFlightAttributes.ContentState) -> FlightCard.Say {
        FlightCard.Say(phase: .init(rawValue: c.phase.rawValue) ?? .flying, name: c.name, origin: c.origin,
                       destination: c.destination, eta: c.etaUnix, start: c.startUnix, estimated: c.estimated,
                       at: c.atUnix, said: c.saidUnix)
    }
}
