import Foundation
import UserNotifications

/// When the radar last heard the aircraft in "My flights and aircraft", for
/// the times the app was not open to hear it itself, and where it heard the
/// flights in the list. Two places say:
///
/// - the radar's alerts still in Notification Center, or tapped. Read on this
///   phone, so it works anywhere;
/// - at home, the radar's own record (/api/watch-heard). It is asked for a
///   whole block of addresses, the first two digits of six, so nothing sent
///   says which aircraft is in the list; the public address has no such page
///   and is never asked.
@MainActor
final class LastHeard {
    static let shared = LastHeard()

    /// One alert the radar sent about an aircraft.
    struct Told: Sendable {
        var hex: String
        var at: Int
        /// The radar never sends this kind about a hidden aircraft or one in
        /// a category about private people.
        var cleared: Bool

        init?(_ info: [String: Any]?, at: Date) {
            guard let kind = info?["kind"] as? String, ["notable", "low_overhead", "helicopter", "emergency"].contains(kind),
                  let hex = (info?["hex"] as? String)?.lowercased(), hex.count == 6 else { return nil }
            self.hex = hex
            self.at = Int(at.timeIntervalSince1970)
            cleared = kind == "notable"
        }
    }

    private struct Answer: Decodable { let heard: [String: Int] }
    private struct Trails: Decodable {
        struct Run: Decodable { let flight: String?; let points: [[Double?]] }
        let trails: [String: [Run]]
    }

    /// The radar is asked again no sooner than this.
    private static let everyS: TimeInterval = 60

    private weak var tracker: WatchTracker?
    /// Told before the tracker had the list (a tap that opened the app).
    private var waiting: [Told] = []
    private var askedAt = Date.distantPast

    func attach(_ tracker: WatchTracker) {
        self.tracker = tracker
        let early = waiting
        waiting = []
        told(early)
        tracker.askTrails = { [weak self] hexes in Task { await self?.trails(hexes) } }
        Task { await look() }
    }

    func told(_ alerts: [Told]) {
        guard let tracker else { waiting += alerts; return }
        for cleared in [true, false] {
            tracker.heard(Dictionary(alerts.filter { $0.cleared == cleared }.map { ($0.hex, $0.at) }, uniquingKeysWith: max),
                          cleared: cleared)
        }
    }

    /// The radar's own trails of the flights in the list, for the hours the
    /// app was closed (#171). Asked as above: at home, by the block.
    private func trails(_ hexes: Set<String>) async {
        guard let tracker, !DemoFeed.isOn, APIConfig.hasRadar else { return }
        await Endpoint.shared.resolve()
        guard Endpoint.shared.whereNow == .home else { return }
        let base = APIConfig.baseURL.trimmingCharacters(in: CharacterSet(charactersIn: "/"))
        for prefix in Set(hexes.map { String($0.prefix(2)) }).sorted() {
            guard let url = URL(string: base + "/api/watch-trails?prefix=" + prefix) else { return }
            let req = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 6)
            guard let (data, resp) = try? await URLSession.radar.data(for: req) else { return }
            let status = (resp as? HTTPURLResponse)?.statusCode
            let asked = hexes.filter { $0.hasPrefix(prefix) }
            // an older radar has no such page: there is nothing to wait for
            if status == 404 { tracker.radarTrails([:], for: asked); continue }
            guard status == 200, let answer = try? JSONDecoder().decode(Trails.self, from: data) else { return }
            let now = Date().timeIntervalSince1970
            var heard: [String: [String: [Watch.Heard]]] = [:]
            for hex in asked {
                for run in answer.trails[hex] ?? [] {
                    guard let flight = run.flight else { continue }
                    heard[hex, default: [:]][WatchMatch.normalCallsign(flight), default: []] += run.points.compactMap { p in
                        guard p.count == 4, let ago = p[0], let lat = p[1], let lon = p[2],
                              abs(ago) < 1e6, abs(lat) <= 90, abs(lon) <= 180 else { return nil }
                        let ground = p[3].map { $0 <= 0 } ?? false
                        return Watch.Heard(lat: lat, lon: lon, altFt: ground ? nil : p[3], ground: ground,
                                           at: Int((now - ago).rounded()), antenna: true)
                    }
                }
            }
            tracker.radarTrails(heard, for: asked)
        }
    }

    func look() async {
        guard let tracker, !DemoFeed.isOn else { return }
        guard !tracker.aircraftKept.isEmpty else { return }
        told(await UNUserNotificationCenter.current().deliveredNotifications().compactMap {
            Told($0.request.content.userInfo["stratoscan"] as? [String: Any], at: $0.date)
        })
        guard APIConfig.hasRadar, Date().timeIntervalSince(askedAt) >= Self.everyS else { return }
        await Endpoint.shared.resolve()
        guard Endpoint.shared.whereNow == .home else { return }
        askedAt = Date()
        // the home address by name: the one in use may change meanwhile
        let base = APIConfig.baseURL.trimmingCharacters(in: CharacterSet(charactersIn: "/"))
        for prefix in Set(tracker.aircraftKept.map { String($0.prefix(2)) }).sorted() {
            guard let url = URL(string: base + "/api/watch-heard?prefix=" + prefix) else { return }
            let req = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 6)
            // an older radar has no such page: the list says what it did
            guard let (data, resp) = try? await URLSession.radar.data(for: req),
                  (resp as? HTTPURLResponse)?.statusCode == 200,
                  let answer = try? JSONDecoder().decode(Answer.self, from: data) else { return }
            tracker.heard(answer.heard, cleared: true)
        }
    }
}
