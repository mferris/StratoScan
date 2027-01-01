import Foundation
import UIKit

/// The radars this phone is paired with. A radar's own screen shows a QR code
/// holding `stratoscan://pair?u=<unit>&s=<one-time secret>&k=<key>&h=<LAN address>`
/// (the older scheme some units use is still accepted);
/// scanning it (Camera app or in-app) lands here. The secret goes to the
/// relay once and is never stored; the key, on a radar that gives one, is for
/// the radar alone and never goes to the relay (PairKey); the LAN and public addresses, when
/// present, point the radar view at this radar if it reads none yet.
@MainActor
final class PairingStore: ObservableObject {
    struct Radar: Codable, Identifiable, Equatable {
        let unit: String
        var name: String
        var host: String?
        var pairedAt: Date
        /// True once the owner names it on this phone; the radar's own name
        /// (roadmap 2.17) then no longer replaces it. Optional so radars
        /// saved before this decode.
        var ownName: Bool?
        /// False for a radar this phone's location is kept from: one set up
        /// from the phone, or paired by a link opened from outside the app,
        /// starts so (SR-06, 2026-11-15), until the owner turns it on for
        /// that radar. Optional so radars saved before this decode; they go
        /// on as they were (nil shares).
        var shareLocation: Bool?
        var id: String { unit }
    }

    @Published private(set) var radars: [Radar] = []
    @Published var busy = false
    @Published var message: String?

    private nonisolated static let storeKey = "radome.pairedRadars"
    private let relay = RelayClient()
    /// The app's one store, for WatchListReporter.
    private(set) static weak var current: PairingStore?

    init() {
        Self.current = self
        if let data = UserDefaults.standard.data(forKey: Self.storeKey),
           let saved = try? JSONDecoder().decode([Radar].self, from: data) {
            radars = saved
            // Paired before 2.17, nothing recorded whether the owner named it.
            // The app's own default was "Radar N"; anything else they typed.
            var migrated = false
            for i in radars.indices where radars[i].ownName == nil {
                radars[i].ownName = radars[i].name.range(of: #"^Radar \d+$"#, options: .regularExpression) == nil
                migrated = true
            }
            if migrated { save() }
        }
    }

    private func save() {
        if let data = try? JSONEncoder().encode(radars) {
            UserDefaults.standard.set(data, forKey: Self.storeKey)
        }
    }

    /// The radars paired on this phone, by unit id, as saved: for the
    /// location report, which may run in the background with no store about,
    /// and for the public address learned at home (2026-10-26). The relay
    /// never adds to this list; refresh() only takes from it.
    nonisolated static func savedUnits() -> Set<String> { savedUnitsIfKnown() ?? [] }

    /// With the app on screen, so that the saved radars can be read: with
    /// none, the keys an earlier installation left in the keychain go.
    func forgetOldKeys() {
        guard radars.isEmpty, Self.savedUnits().isEmpty, UIApplication.shared.isProtectedDataAvailable else { return }
        PairKey.forgetAll()
    }

    /// The same, or nothing when there is no saved list to read: never
    /// paired, or the phone has not been unlocked since a restart. The two
    /// can't be told apart, so neither is taken for "unpaired" (#159).
    nonisolated static func savedUnitsIfKnown() -> Set<String>? {
        struct Saved: Decodable { let unit: String }
        guard let data = UserDefaults.standard.data(forKey: storeKey),
              let saved = try? JSONDecoder().decode([Saved].self, from: data) else { return nil }
        return Set(saved.map(\.unit))
    }

    /// The radars as saved, for where no store is about.
    nonisolated static func savedRadars() -> [Radar] {
        UserDefaults.standard.data(forKey: storeKey).flatMap { try? JSONDecoder().decode([Radar].self, from: $0) } ?? []
    }

    /// The one the map reads, when it is among them; else the first.
    nonisolated static func main(of radars: [Radar]) -> String? {
        (radars.first { r in r.host.map { APIConfig.baseURL == "http://\($0)" } ?? false } ?? radars.first)?.unit
    }

    /// The radar view isn't reading a radar of its own yet: the home address
    /// is still the factory default and there is no away address. Only then
    /// does a pairing link set them (2026-10-26). A link can come from any
    /// page or message, so it never moves the radar view off the radar it
    /// reads now, nor replaces its away address.
    nonisolated static var radarViewUnset: Bool {
        APIConfig.baseURL == APIConfig.defaultBaseURL && APIConfig.awayURL == nil
    }

    /// Of the radars paired here, those the owner has kept this phone's
    /// location from (shareLocation false), as saved: for the location
    /// report, as savedUnits() is.
    nonisolated static func locationWithheld() -> Set<String> {
        struct Saved: Decodable { let unit: String; let shareLocation: Bool? }
        guard let data = UserDefaults.standard.data(forKey: storeKey),
              let saved = try? JSONDecoder().decode([Saved].self, from: data) else { return [] }
        return Set(saved.filter { $0.shareLocation == false }.map(\.unit))
    }

    /// The owner's switch for one radar (Settings › Paired radars). Off
    /// also takes back what the relay holds for it.
    func setShareLocation(_ on: Bool, unit: String) {
        guard let i = radars.firstIndex(where: { $0.unit == unit }), (radars[i].shareLocation != false) != on else { return }
        radars[i].shareLocation = on
        save()
        ApproachReporter.shared.sharingChanged(unit: unit, on: on)
        WatchListReporter.shared.choicesChanged()
    }

    struct Link: Equatable {
        let unit: String
        let secret: String
        let host: String?
        var publicURL: String? = nil
        /// The radar's own name, from its setup ("Raleigh"), when the link has one.
        var name: String? = nil
        /// For this phone to prove to the radar that it read its code.
        var key: Data? = nil
    }

    /// A pairing link, or nil for anything else. Strict about shapes: the
    /// unit id is an Ed25519 key (43 base64url chars), the secret 16-64 chars.
    nonisolated static func parse(_ url: URL) -> Link? {
        guard ["stratoscan", "radome"].contains(url.scheme?.lowercased() ?? ""), url.host?.lowercased() == "pair",
              let items = URLComponents(url: url, resolvingAgainstBaseURL: false)?.queryItems else { return nil }
        func q(_ n: String) -> String? { items.first { $0.name == n }?.value }
        let b64url = CharacterSet(charactersIn: "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_")
        guard let u = q("u"), u.count == 43, u.unicodeScalars.allSatisfy(b64url.contains),
              let s = q("s"), (16...64).contains(s.count), s.unicodeScalars.allSatisfy(b64url.contains)
        else { return nil }
        // The radar's home address: a home-network one only, as a setup link's
        // (2026-10-26); radars put their private IPv4 address here.
        let h = q("h").flatMap { RadarSetup.isPrivateHost($0) ? $0 : nil }
        // The radar's public address (its Tailscale Funnel), HTTPS only.
        let p = q("p").flatMap { v -> String? in
            guard v.count <= 200, let u = URL(string: v), u.scheme == "https", u.host != nil else { return nil }
            return v
        }
        return Link(unit: u, secret: s, host: h, publicURL: p, name: q("n").flatMap(Self.cleanName), key: q("k").flatMap(PairKey.read))
    }

    /// A radar's name as the radar gives it: 1-32 characters, no control
    /// characters, whitespace tidied. Mirrors setup-server.py's clean_name.
    nonisolated static func cleanName(_ v: String) -> String? {
        let t = v.split(whereSeparator: \.isWhitespace).joined(separator: " ")
        guard (1...32).contains(t.count),
              !t.unicodeScalars.contains(where: { $0.properties.generalCategory == .control
                                                  || $0.properties.generalCategory == .format })
        else { return nil }
        return t
    }

    /// A link waiting for the owner to confirm. Any web page or message can
    /// open a stratoscan:// link, so nothing pairs without an explicit yes.
    @Published var pendingLink: Link?

    /// Handles a scanned or opened link. Returns false when it is not ours.
    @discardableResult
    func handle(_ url: URL) -> Bool {
        guard let link = Self.parse(url) else { return false }
        pendingLink = link
        return true
    }

    /// Counts the pairings that gave the radar view its radar. The demo ends
    /// then (#117, 2026-12-06): it went on over the radar just set up. One
    /// that leaves the view's addresses alone leaves the demo on too.
    @Published private(set) var viewGiven = 0

    /// The setup found the radar, and the view reads it from now on.
    func gaveView() { viewGiven += 1 }

    private var demoStays: String { DemoFeed.isOn ? " The demo is still on: Settings turns it off." : "" }

    /// The owner's yes to a link opened from outside the app.
    func confirmPending() {
        guard let link = pendingLink else { return }
        pendingLink = nil
        Task { await pair(link, fromOutside: true) }
    }

    /// Pairs with the radar a link names. `fromOutside` is true for a link
    /// some other app, page or message opened, and false for a code read in
    /// the app's own scanner, where the owner is standing at their radar.
    /// A radar new to this phone by an outside link starts without the
    /// phone's location (SR-06, 2026-11-15), as one set up from the phone
    /// does: the link alone says which radar it is. Pairing again with a
    /// radar already here never changes the owner's choice for it.
    func pair(_ link: Link, fromOutside: Bool) async {
        busy = true
        defer { busy = false }
        do {
            try await relay.pair(unit: link.unit, secret: link.secret, name: PhoneName.current)
            let first = WatchListReporter.shared.wouldBeMain
            PairKey.keep(link.key, for: link.unit)
            let name = link.name ?? "Radar \(radars.count + 1)"
            var withheld = false
            if let i = radars.firstIndex(where: { $0.unit == link.unit }) {
                radars[i].host = link.host ?? radars[i].host
                if radars[i].ownName != true, let n = link.name { radars[i].name = n }
            } else {
                radars.append(Radar(unit: link.unit, name: name, host: link.host, pairedAt: Date(), ownName: false,
                                    shareLocation: fromOutside ? false : nil))
                withheld = fromOutside
            }
            save()
            ApproachReporter.shared.forgetStranger(link.unit)
            var said = "Paired. Alerts from this radar will come to this phone."
            if first { said += " " + WatchAlertWords.canShow }
            let addressed = link.host != nil || link.publicURL != nil
            if Self.radarViewUnset {
                if let h = link.host { APIConfig.baseURL = "http://\(h)" }
                if let p = link.publicURL { APIConfig.awayURL = p }
                if addressed { viewGiven += 1 } else { said += demoStays }
            } else {
                if addressed { said += " The radar view's addresses are as they were; Settings › Radar view has them." }
                said += demoStays
            }
            if withheld {
                said += " It isn't told where this phone is. For alerts about where you are, turn that on under Settings › Paired radars, on this radar's page."
            }
            message = said
            // a phone's first radar gets its flights (#168)
            WatchListReporter.shared.choicesChanged()
            WatchListReporter.shared.codeRead(link.unit)
            // Now the reason for notifications is obvious; ask (once) and register.
            await PushManager.shared.enable()
        } catch {
            message = error.localizedDescription
        }
    }

    /// A radar just paired by setting it up from this phone (2.18): the
    /// relay already linked them, so this only records it and asks for alerts.
    /// A radar new to this phone starts without the phone's location
    /// (SR-06, 2026-11-15): the setup flow takes the radar's id from whatever
    /// answered, so the owner turns that on for it afterwards, by name.
    /// `key` is the one this phone made and handed to the radar itself.
    func adopt(unit: String, name: String, host: String?, key: Data? = nil) {
        let first = WatchListReporter.shared.wouldBeMain
        PairKey.keep(key, for: unit)
        if let i = radars.firstIndex(where: { $0.unit == unit }) {
            radars[i].host = host ?? radars[i].host
            if radars[i].ownName != true { radars[i].name = name }
        } else {
            radars.append(Radar(unit: unit, name: name, host: host, pairedAt: Date(), ownName: false, shareLocation: false))
        }
        save()
        ApproachReporter.shared.forgetStranger(unit)
        WatchListReporter.shared.choicesChanged()
        WatchListReporter.shared.codeRead(unit)
        message = "Set up and paired. Alerts from \(name) will come to this phone." + (first ? " " + WatchAlertWords.canShow : "")
        if radars.first(where: { $0.unit == unit })?.shareLocation == false {
            message = (message ?? "") + " It doesn't get this phone's location; for alerts about where you are, turn that on under Settings › Paired radars › \(name)."
        }
        // the radar view reads it once the setup has found it (RadarSetup.find)
        if Self.radarViewUnset { viewGiven += 1 } else { message = (message ?? "") + demoStays }
        Task { await PushManager.shared.enable() }
    }

    /// Where the radar answers on the home network, once found.
    func setHost(_ host: String, unit: String) {
        guard let i = radars.firstIndex(where: { $0.unit == unit }) else { return }
        radars[i].host = host
        save()
    }

    /// A radar the relay lists for this phone that was never paired here
    /// (ApproachReporter.strangers): unpaired at the relay.
    func unpair(stranger unit: String) async {
        busy = true
        defer { busy = false }
        do {
            try await relay.unpair(unit: unit)
            PairKey.keep(nil, for: unit)
            ApproachReporter.shared.forgetStranger(unit)
            message = "Unpaired from that radar."
        } catch {
            message = error.localizedDescription
        }
    }

    func unpair(_ radar: Radar) async {
        busy = true
        defer { busy = false }
        do {
            try await relay.unpair(unit: radar.unit)
            radars.removeAll { $0.unit == radar.unit }
            save()
            PairKey.keep(nil, for: radar.unit)
            // the relay deleted this phone's watch list with the pairing;
            // the keys and the switch go here (#159)
            WatchListReporter.shared.choicesChanged()
            message = "Unpaired from \(radar.name)."
            // Any unpairing: everything from AeroDataBox goes from every
            // watch (docs/flight-lookups.md); a later lookup brings it back
            // if this phone may still have it.
            NotificationCenter.default.post(name: WatchTracker.noPairings, object: nil)
            // The radar view's addresses, when pairing with this radar filled
            // them in: left behind, the app went on counting a radar it no
            // longer had, and the screens for someone without one never
            // showed (review, 2026-11-15). An address typed by hand for some
            // other radar is its owner's, and stays.
            // The view goes to another paired radar's home address when there
            // is one. The away address is the radar's at the home address, so
            // it goes with it (the next radar gives its own at home). With no
            // radar left and no address typed, nothing may read an away
            // address either: one paired by its public address alone left it.
            let wasRead = radar.host.map { APIConfig.baseURL == "http://\($0)" } ?? false
            if wasRead {
                APIConfig.baseURL = radars.compactMap(\.host).first.map { "http://\($0)" } ?? APIConfig.defaultBaseURL
                message = "Unpaired from \(radar.name). The radar view no longer reads it."
            }
            if wasRead || (radars.isEmpty && APIConfig.baseURL == APIConfig.defaultBaseURL) {
                APIConfig.awayURL = nil
                APIConfig.awayOffered = nil
            }
        } catch {
            message = error.localizedDescription
        }
    }

    /// Names the radar on this phone. Empty goes back to the radar's own
    /// name, picked up by refreshNames(); unchanged changes nothing.
    func rename(_ radar: Radar, to name: String) {
        guard let i = radars.firstIndex(where: { $0.unit == radar.unit }) else { return }
        let t = name.trimmingCharacters(in: .whitespacesAndNewlines)
        if t.isEmpty {
            guard radars[i].ownName == true else { return }
            radars[i].ownName = false
            save()
            Task { await refreshNames() }
            return
        }
        guard t != radars[i].name else { return }
        radars[i].name = String(t.prefix(40))
        radars[i].ownName = true
        save()
    }

    /// Follow a rename made on the radar: ask each radar on the home network
    /// for its name (its setup server's hello, which is LAN-only, so this
    /// only works at home; away, the last name stays). A name set on this
    /// phone wins.
    /// Radars whose own check last found their public web address down (#82),
    /// from their hello at home, so the app says so before the owner leaves
    /// and needs it. The radar repairs it itself; this only tells.
    @Published private(set) var publicAddressDown: [String: PublicAddressIssue] = [:]
    struct PublicAddressIssue: Equatable { let reason: String?; let lastRepair: Date? }

    /// At home: each radar's hello, for a rename made on the radar (2.17) and
    /// whether its public web address works (#82).
    func refreshNames() async {
        struct Hello: Decodable {
            struct Public: Decodable { let ok: Bool?; let reason: String?; let lastRepair: Double? }
            let name: String?
            let publicAddress: Public?
        }
        for radar in radars {
            guard let host = radar.host, let url = URL(string: "http://\(host)/setup/api/hello"),
                  let (data, resp) = try? await URLSession.radar.data(for: URLRequest(url: url, timeoutInterval: 3)),
                  (resp as? HTTPURLResponse)?.statusCode == 200,
                  let hello = try? JSONDecoder().decode(Hello.self, from: data)
            else { continue }
            if let pa = hello.publicAddress, pa.ok == false {
                publicAddressDown[radar.unit] = PublicAddressIssue(
                    reason: pa.reason, lastRepair: pa.lastRepair.map { Date(timeIntervalSince1970: $0) })
            } else {
                publicAddressDown[radar.unit] = nil
            }
            guard let name = hello.name.flatMap(Self.cleanName),
                  let i = radars.firstIndex(where: { $0.unit == radar.unit }),
                  radars[i].name != name, radars[i].ownName != true
            else { continue }
            radars[i].name = name
            save()
        }
    }

    /// The relay is the authority for what it no longer lists: a radar that
    /// unpaired this phone from its own screen (or was factory reset)
    /// disappears here too. It is not for what it adds: a radar it lists
    /// that was never paired here is not taken on, only noted (2026-10-26).
    func refresh() async {
        do {
            let listed = try await relay.units().map(\.unit)
            let live = Set(listed)
            let before = radars.count
            for gone in radars where !live.contains(gone.unit) { PairKey.keep(nil, for: gone.unit) }
            radars.removeAll { !live.contains($0.unit) }
            if radars.count != before { save() }
            ApproachReporter.shared.vet(listed)
            if radars.count != before { WatchListReporter.shared.choicesChanged() }
            // Unpaired from a radar (here or at the radar), or paired with
            // none: everything from AeroDataBox goes from every watch (the
            // tracker).
            if listed.isEmpty || radars.count != before {
                NotificationCenter.default.post(name: WatchTracker.noPairings, object: nil)
            }
        } catch {
            // Offline: keep what we know; the next refresh settles it.
        }
    }
}
