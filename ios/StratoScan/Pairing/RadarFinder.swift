import Foundation
import Network

/// Finds a paired radar on the home network after its address has changed
/// (#76). Every radar advertises `_stratoscan._tcp` (deploy/avahi-stratoscan.service);
/// this browses for it, asks each radar found who it is (the LAN-only
/// `/setup/api/hello` carries its unit id, a public fact), and returns the
/// first that is paired with this phone. Without this, when
/// the router gives a radar a new address, the app sits on the old one, out
/// of reach, until the owner retypes it.
enum RadarFinder {
    /// The home address ("http://<IPv4>") of a paired radar, or nil. Also
    /// records the address on the paired radar, so Settings shows it.
    static func find(pairing: PairingStore, timeout: TimeInterval = 4) async -> String? {
        let units = await MainActor.run { Set(pairing.radars.map(\.unit)) }
        guard !units.isEmpty else { return nil }
        // Only a home-network address (2026-10-26): the one found becomes the
        // radar view's home address, and anything on the network may answer.
        for host in await browse(timeout: timeout) where RadarSetup.isPrivateHost(host) {
            if let unit = await helloUnit("http://\(host)"), units.contains(unit) {
                await MainActor.run { pairing.setHost(host, unit: unit) }
                return "http://\(host)"
            }
        }
        return nil
    }

    /// The address Settings offers for the radar view (#94, 2026-10-28): that
    /// of a paired radar which answers there now, by its own id. The one kept
    /// from the pairing can be long out of date, and taking it sent the app
    /// away. Nil when the view already reads that radar, or none answers.
    static func homeToOffer(pairing: PairingStore, reading: String) async -> String? {
        let radars = await MainActor.run { pairing.radars.map { (unit: $0.unit, host: $0.host) } }
        guard !radars.isEmpty else { return nil }
        let base = reading.trimmingCharacters(in: CharacterSet(charactersIn: "/ "))
        let read = await helloUnit(base.contains("://") ? base : "http://\(base)")
        for r in radars where r.unit != read {
            if let h = r.host, await helloUnit("http://\(h)") == r.unit { return h }
        }
        // None where it was: look round the network, unless the view has its radar.
        guard !radars.contains(where: { $0.unit == read }) else { return nil }
        return await find(pairing: pairing).map { String($0.dropFirst("http://".count)) }
    }

    /// The IPv4 address of every `_stratoscan._tcp` service seen within the
    /// timeout. IPv4 only: an IPv6 link-local address needs a scope id that a
    /// URL cannot carry.
    private static func browse(timeout: TimeInterval) async -> [String] {
        await withCheckedContinuation { (cont: CheckedContinuation<[String], Never>) in
            let queue = DispatchQueue(label: "stratoscan.finder")
            let state = BrowseState()
            let browser = NWBrowser(for: .bonjour(type: "_stratoscan._tcp", domain: nil), using: .tcp)
            let finish = {
                guard !state.done else { return }
                state.done = true
                browser.cancel()
                state.connections.forEach { $0.cancel() }
                cont.resume(returning: state.found)
            }
            browser.browseResultsChangedHandler = { results, _ in
                for result in results where !state.seen.contains(result.endpoint) {
                    state.seen.insert(result.endpoint)
                    let tcp = NWParameters.tcp
                    if let ip = tcp.defaultProtocolStack.internetProtocol as? NWProtocolIP.Options { ip.version = .v4 }
                    let connection = NWConnection(to: result.endpoint, using: tcp)
                    state.connections.append(connection)
                    connection.stateUpdateHandler = { s in
                        guard case .ready = s else { return }
                        if case let .hostPort(host, _)? = connection.currentPath?.remoteEndpoint,
                           case let .ipv4(address) = host {
                            let text = "\(address)"
                            if !state.found.contains(text) { state.found.append(text) }
                        }
                        connection.cancel()
                    }
                    connection.start(queue: queue)
                }
            }
            browser.stateUpdateHandler = { s in
                if case .failed = s { finish() }
            }
            browser.start(queue: queue)
            queue.asyncAfter(deadline: .now() + timeout) { finish() }
        }
    }

    /// Who answers at this address: the unit id from its LAN-only hello.
    private static func helloUnit(_ base: String) async -> String? {
        struct Hello: Decodable { let unit: String? }
        guard let url = URL(string: base + "/setup/api/hello") else { return nil }
        let req = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 2)
        guard let (data, resp) = try? await URLSession.radar.data(for: req),
              (resp as? HTTPURLResponse)?.statusCode == 200 else { return nil }
        return (try? JSONDecoder().decode(Hello.self, from: data))?.unit
    }
}

/// The browse's working state, touched only on its own serial queue.
private final class BrowseState: @unchecked Sendable {
    var done = false
    var found: [String] = []
    var seen = Set<NWEndpoint>()
    var connections: [NWConnection] = []
}
