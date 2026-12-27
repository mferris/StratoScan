import Foundation

/// Keeps the turbulence forecast for the flights in the list that are in the
/// air (#256): read from the relay every ten minutes while there is one, and
/// matched to each flight's way here. Nothing is asked with the public
/// network off, in the demo, or with no such flight.
@MainActor
final class TurbulenceWatch: ObservableObject {
    static let shared = TurbulenceWatch()

    @Published private(set) var ahead: [UUID: TurbulenceAhead] = [:]

    static let everyS = 600, againS = 60, keepS = 3_600

    private var forecast: TurbulenceForecast?
    private var readAt = 0, notBefore = 0, misses = 0
    private var asking = false, readWhole = false

    /// The next moderate or severe stretch, in one line; nothing when none is known of.
    func next(_ id: UUID, now: Int, spoken: Bool = false) -> String? {
        ahead[id]?.stretches.first { $0.to > now && $0.level != .light }.map { TurbulenceWords.line($0, now: now, spoken: spoken) }
    }

    func look(_ watches: [Watch], model: RadarViewModel, now: Int = WatchList.now()) {
        let on = model.networkOn && !model.isDemo && !model.networkPaused
        let flying = on ? model.watchMarks.filter { $0.kind == .flight && $0.pathShown && $0.position != nil && ($0.etaS ?? 0) > 0 } : []
        if !flying.isEmpty { ask(now: now) }
        var out: [UUID: TurbulenceAhead] = [:]
        if let f = forecast, now - readAt <= Self.keepS {
            for m in flying {
                guard let here = m.position, let dest = m.destination, let eta = m.etaS,
                      let last = watches.first(where: { $0.id == m.id })?.matched?.last, let alt = last.altFt else { continue }
                out[m.id] = TurbulenceAhead.look(f, from: here, to: dest, alt: alt, vrate: last.vrate, gs: last.gs ?? 0,
                                               airliner: m.scheduled, heardAt: last.at, etaS: eta, now: now)
            }
        }
        if out != ahead { ahead = out }
        model.turbulence = out.mapValues(\.stretches)
    }

    private func ask(now: Int) {
        guard !asking, now >= notBefore else { return }
        asking = true
        Task {
            let r = await RelayClient().turbulence()
            asking = false
            let then = WatchList.now()
            let whole = r.forecast?.missing.allSatisfy { $0 == "reports" } == true
            // a whole forecast is not given up for a part of one while it is good
            if let f = r.forecast, whole || forecast == nil || then - readAt > Self.keepS || !readWhole {
                forecast = f
                readAt = then
                readWhole = whole
            }
            misses = whole ? 0 : misses + 1
            // no answer, or part of one: again in a minute, then less often
            let wait = whole ? Self.everyS : min(Self.everyS, Self.againS << min(misses - 1, 4))
            notBefore = then + max(wait, Int(min(3_600, max(0, r.retryAfter ?? 0))))
        }
    }
}
