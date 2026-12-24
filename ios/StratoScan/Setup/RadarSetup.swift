import CoreLocation
import CryptoKit
import Foundation
import NetworkExtension
import UIKit

/// Setting up a new radar from the app (roadmap 2.18).
///
/// A new radar's first-run screen shows one QR code:
///   stratoscan://setup?c=<claim code>&w=<setup network>&k=<password>&a=<address>
///   stratoscan://setup?c=<claim code>&h=<LAN address>     (already on a network)
/// Everything in it is on the screen in words too; the code saves typing it.
///
/// The flow, all from the phone:
/// 1. Join the radar's setup network (NEHotspotConfiguration), unless it's
///    already on the home network.
/// 2. Claim it with the code, with an admin password the app makes and keeps
///    in the Keychain.
/// 3. The time zone and region, and a name. Then where the radar is: this
///    phone's position is the first choice offered, and is asked of iOS and
///    sent only when the owner taps it (#109, 2026-12-04; SR-06); the other
///    choice leaves the location and airport to the radar's own screen.
/// 4. The home WiFi. The radar joins it in the background and confirms once
///    it is really online: the setup network goes when it leaves, and the
///    phone with it, so the phone can't confirm (deploy/setup-server.py,
///    join_in_background).
/// 5. Pairing, with no second QR code: the phone made a one-time secret and
///    gave the radar only its SHA-256, which the radar offers to the relay
///    once online. Back on its own WiFi, the phone pairs with the secret.
/// 6. Find the radar on the home network by name (<hostname>.local).
@MainActor
final class RadarSetup: ObservableObject {
    struct Link: Equatable {
        let code: String
        let ssid: String?
        let psk: String?
        let address: String?
        let lan: String?
        /// SHA-256 (hex) of the radar's own certificate, from the link on its
        /// screen: then the flow runs over https and accepts only that
        /// certificate (security review 2026-10-04, item 9). A radar made
        /// before certificates has none, and keeps plain http.
        var fingerprint: String? = nil
        /// Where the radar answers during setup.
        var base: String { "\(fingerprint == nil ? "http" : "https")://\(address ?? lan ?? "10.42.0.1")" }
        var onSetupNetwork: Bool { ssid != nil }
    }

    enum Step: Equatable {
        case joining, use, health, claiming, details, name, wifi, switching, pairing, finding, done
        case failed(String)
    }

    /// An airport as the radar's answer to a new location names it (#107,
    /// 2026-12-04): its code, its name, and how far it is from the radar.
    struct AirportChoice: Decodable, Equatable, Identifiable {
        let code: String
        let name: String?
        let distanceNm: Double?
        var id: String { code }
        /// "CLT, 12 nm": short enough for a button.
        var short: String {
            distanceNm.map { "\(code), \(Int($0.rounded())) nm" } ?? code
        }
    }

    /// The radar's answer to a new location (#107, 2026-12-04): the three
    /// nearest airports, the home airport with its distance from the new
    /// place, whether that is too far (over 75 nm), and the airport the
    /// radar picked itself because it had none. The radar never switches on
    /// its own when its airport is too far, so the owner is asked.
    struct Located: Decodable {
        /// The location the radar saved, as it echoes it back (#109,
        /// 2026-12-04): source is "phone" when it knew where it came from.
        struct Saved: Decodable {
            let lat: Double?
            let lon: Double?
            let source: String?
        }
        let result: Saved?
        let nearestAirports: [AirportChoice]?
        let homeAirport: AirportChoice?
        let airportStale: Bool?
        let airport: AirportChoice?
    }

    /// What the name screen puts to the owner after the radar's new location
    /// (#107, 2026-12-04), as the radar's screen and its setup page do. Over
    /// 75 nm (stale): switch to the nearest airport, to one of the next two,
    /// or keep the one it has. Nearer: it stays, with the nearest a tap away
    /// (picked says the radar had none and chose the nearest itself).
    struct AirportQuestion: Equatable {
        let home: AirportChoice
        let nearest: [AirportChoice]
        let stale: Bool
        let picked: Bool
    }

    /// The question for a radar's answer, or nil when there is nothing to
    /// offer: no home airport (none could be picked), or none of the nearest
    /// three is another airport.
    nonisolated static func airportQuestion(_ a: Located) -> AirportQuestion? {
        guard let home = a.homeAirport else { return nil }
        let others = (a.nearestAirports ?? []).filter { $0.code != home.code }
        guard !others.isEmpty else { return nil }
        let stale = a.airportStale == true
        return AirportQuestion(home: home, nearest: Array(others.prefix(3)), stale: stale,
                               picked: !stale && a.airport?.code == home.code)
    }

    /// The radar's place as its owner's settings show it (#108,
    /// 2026-12-04): the coordinates, the address they were picked from when
    /// they came from an address search (on the radar's own screen or its
    /// setup page; this app sets a location only from the phone's position),
    /// whether they came from a phone instead (#109, 2026-12-04), and the
    /// home airport. Read with the setup session, kept only in memory for
    /// the Done step, and never logged or sent anywhere else.
    struct SettingsPlace: Equatable {
        let lat: Double
        let lon: Double
        let address: String?
        let fromPhone: Bool
        let airport: String?
        var coordinates: String { String(format: "%.4f, %.4f", lat, lon) }
    }

    /// Why a position from this phone was not sent (#109, 2026-12-04). The
    /// radar's location is only as good as the fix, and a coarse or stale
    /// one (a cell-tower guess, or where the phone was a while ago) would
    /// put the radar, its range rings and its airport in the wrong place.
    enum FixRefusal: Error, Equatable {
        case notAllowed
        case noFix
        case tooCoarse(Int)
        case tooOld
        /// Precise Location is off for StratoScan, and stayed off when iOS
        /// asked (#109, 2026-12-04): every fix is then a kilometer or more
        /// out, so standing by a window would never help.
        case notPrecise
    }

    /// The worst accuracy taken, in meters, and the oldest fix, in seconds.
    nonisolated static let fixAccuracyLimit = 100.0
    nonisolated static let fixAgeLimit = 60.0

    /// Whether one fix will do: nil when it will, else why not. A negative
    /// accuracy is iOS saying the position is not valid.
    nonisolated static func refusal(accuracy: Double, age: TimeInterval) -> FixRefusal? {
        guard accuracy.isFinite, accuracy >= 0 else { return .noFix }
        guard accuracy <= fixAccuracyLimit else { return .tooCoarse(Int(min(accuracy, 100_000).rounded(.up))) }
        guard age.isFinite, age <= fixAgeLimit else { return .tooOld }
        return nil
    }

    /// What the owner is told when no position was sent, with the other
    /// way to set the location, since the app has no address entry of its
    /// own: the radar's screen has the address search.
    nonisolated static func refusalMessage(_ r: FixRefusal) -> String {
        let later = "or set it later on the radar's screen, under Settings."
        switch r {
        case .notAllowed:
            return "StratoScan isn't allowed to use this phone's location. Allow it in the Settings app, under Privacy & Security › Location Services, then try again, " + later
        case .noFix, .tooOld:
            return "This phone didn't get a fresh position in time, so nothing was sent. Try again next to the radar, " + later
        case .tooCoarse(let m):
            return "This phone's position was only good to about \(m) m, and the radar needs it within \(Int(fixAccuracyLimit)) m, so nothing was sent. Try again next to the radar, by a window or outside, " + later
        case .notPrecise:
            return "Precise Location is off for StratoScan, so this phone only knows roughly where it is, and nothing was sent. Turn on Precise Location in the Settings app, under Privacy & Security › Location Services › StratoScan, then try again, " + later
        }
    }

    /// The line shown once the radar has taken this phone's position (#109,
    /// 2026-12-04): "Set to this phone's location · 35.8776°N 78.7875°W".
    nonisolated static func phoneResult(lat: Double, lon: Double) -> String {
        let ns = lat < 0 ? "S" : "N", ew = lon < 0 ? "W" : "E"
        return "Set to this phone's location · "
            + String(format: "%.4f°%@ %.4f°%@", abs(lat), ns, abs(lon), ew)
    }

    struct Network: Decodable, Identifiable, Hashable {
        let ssid: String
        let signal: Int?
        let secured: Bool?
        var id: String { ssid }
    }

    @Published var link: Link?
    /// A setup link waiting for the owner's yes. Anything can open a
    /// stratoscan:// link, and this flow joins a WiFi network and sends it a
    /// WiFi password, so nothing starts from a link without an explicit tap.
    /// A code scanned on purpose from Settings skips this (see scanned()).
    @Published var pendingLink: Link?
    /// A code scanned in the app that names no certificate, waiting for the
    /// owner's yes to sending the setup unprotected (2026-11-15).
    @Published var unprotectedLink: Link?
    @Published private(set) var step: Step = .joining
    @Published private(set) var detail = ""
    @Published var name = ""
    /// The owner's choice on the name screen: send this phone's position to
    /// the radar as the radar's own. Off until they tap "Use this phone's
    /// location", for every setup (security review 2026-11-03, SR-06): the
    /// flow used to send it straight after the claim, to whatever had
    /// answered. Since #109 (2026-12-04) that button is the first choice
    /// offered, in place of a switch, and only useThisPhone() sets this.
    @Published private(set) var usePhoneLocation = false
    /// The line saying the radar took this phone's position, shown on the
    /// name screen before the setup moves on (#109, 2026-12-04).
    @Published private(set) var phoneResult: String?
    /// Why the phone's position wasn't sent, shown with the way to try
    /// again or set it later (#109, 2026-12-04).
    @Published private(set) var locationProblem: String?
    /// The radar's airport question, held while the owner reads the result
    /// and put up (airportQuestion) when they go on (#109, 2026-12-04).
    private var pendingAirport: AirportQuestion?
    /// "Use this phone's location again" was tapped with a result showing
    /// (#109, 2026-12-04). The result and its held airport question stay
    /// until a new fix is taken: the radar keeps the earlier position when
    /// the new one is refused, so the question about it must still be put.
    private var retakeFix = false
    /// The radar took a location from this phone during this setup. False
    /// with the switch off, the permission refused, no fix in time or the
    /// request failed: the Done step then says where to set it (2026-11-15).
    @Published private(set) var radarLocated = false
    /// Put on the name screen after the new location (#107, 2026-12-04):
    /// a question when the home airport is over 75 nm away, the nearest
    /// as one-tap choices otherwise; answered with
    /// answerAirport(_:), and the setup goes on only then, while the radar is
    /// still reachable to take the answer.
    @Published private(set) var airportQuestion: AirportQuestion?
    /// The radar's location, address and airport for the Done step (#108,
    /// 2026-12-04), read before the radar leaves the setup network.
    @Published private(set) var settingsPlace: SettingsPlace?
    /// Whether the radar just set up is told where this phone is, for the
    /// Done step's switch. Read from the pairing once it is recorded: a
    /// radar new to the phone starts off, one already paired keeps its choice.
    @Published private(set) var sharingWithRadar = false
    @Published private(set) var networks: [Network] = []
    @Published var ssid = ""
    @Published var psk = ""
    @Published private(set) var busy = false
    /// Health reports, asked before the claim (#136, 2026-12-12), with on
    /// pre-selected, as on the radar's screen and its setup page: the answer
    /// goes in the claim itself, which the radar saves before it counts as
    /// set up, so a given radar's #135 turn-on never comes first and no
    /// radar is set up without an answer. Asked when the radar's hello says
    /// it has them (healthAvailable); healthGiven adds the given-radar line.
    @Published var sendHealthReports = true
    @Published private(set) var healthAvailable = false
    @Published private(set) var healthGiven = false
    /// Why the answer couldn't be saved; the claim was refused, so the
    /// question stays up to try again.
    @Published private(set) var healthProblem: String?
    /// What the radar is told it is for, with the claim (#242): this phone's
    /// own answer, or the one given here. Nil when it was skipped, or the
    /// radar doesn't take one.
    @Published private(set) var use: Use?
    /// The answer given here, for a phone that has none of its own yet.
    private var usedHere: Use?
    /// Both, as the radar this phone claimed last was told them: a setup of
    /// it begun again asks nothing, and goes on with these. Until it is
    /// paired, and in memory only.
    private var told: (unit: String, use: Use?, here: Use?)?
    /// Why the last join didn't work, or why Join was refused, for the WiFi
    /// step (#112, 2026-12-05).
    @Published private(set) var wifiProblem: String?
    /// Waiting for the radar to come online has gone on past a minute: the
    /// pairing screen offers Retry (#112, 2026-12-05).
    @Published private(set) var stillWaiting = false
    @Published private(set) var retrying = false
    /// The owner said no to iOS's question about joining the radar's setup
    /// network during the wait (#140, 2026-12-13): the wait stops asking it
    /// on its own, and only Retry asks again.
    private var rejoinDeclined = false
    /// What pair()'s own check asks of retryFromRadar (#140, 2026-12-13):
    /// nil for the owner's Retry. Read and cleared as retryFromRadar starts.
    private var autoCheck: AutoCheck?
    private enum AutoCheck { case homeNetworkOnly, homeThenSetupNetwork }

    /// Where the radar answered on the home network once paired (#142,
    /// 2026-12-13), as "https://<host>": the Done step's "Choose a password"
    /// talks to it there, over the session pinned to the radar's
    /// certificate. Nil when it wasn't found or has no certificate.
    @Published private(set) var radarAddress: String?
    @Published private(set) var passwordBusy = false
    @Published private(set) var passwordChanged = false
    @Published private(set) var passwordProblem: String?
    var canChoosePassword: Bool { radarAddress != nil && link?.fingerprint != nil && unit != nil }

    private var token: String?
    private var unit: String?
    /// The radar's host name from its hello, kept only when it is a single
    /// DNS label (hostLabel).
    private var hostname: String?
    private var secret: String?
    private var pairing: PairingStore?
    /// The flow's work in hand, stopped by Cancel (#86, 2026-10-26): a
    /// canceled setup went on asking the relay and looking for the radar for
    /// up to five minutes, and could still adopt it and change the radar
    /// view's address.
    private var work: Task<Void, Never>?
    /// Counts the setups begun and canceled, so a step still waiting when its
    /// setup was canceled (the name step can wait 15 s for a location) finds
    /// it is no longer its turn, and neither moves the next setup on nor
    /// sends this phone's location to the next radar (review, 2026-11-15).
    private var run = 0

    var active: Bool { link != nil }

    // MARK: - The link

    /// Only a home-network address: a private IPv4 address, with an optional
    /// port, or a .local name. The setup flow sends a WiFi password and makes
    /// an admin password for whatever answers here, so a link must not be able
    /// to point it at a host on the internet.
    nonisolated static func isPrivateHost(_ v: String) -> Bool {
        let host = v.split(separator: ":", maxSplits: 1).first.map(String.init) ?? ""
        let port = v.contains(":") ? String(v.split(separator: ":", maxSplits: 1).last ?? "") : nil
        if let p = port, Int(p).map({ !(1...65535).contains($0) }) ?? true { return false }
        if host.hasSuffix(".local") {
            return host.count <= 64 && host.range(of: #"^[a-z0-9]([a-z0-9-]*[a-z0-9])?\.local$"#, options: [.regularExpression, .caseInsensitive]) != nil
        }
        let segs = host.split(separator: ".", omittingEmptySubsequences: false)
        let parts = segs.compactMap { Int($0) }
        // every segment a number: "10.0.0.1.evil.com" is not an address
        guard segs.count == 4, parts.count == 4, parts.allSatisfy({ (0...255).contains($0) }) else { return false }
        return parts[0] == 10 || (parts[0] == 192 && parts[1] == 168) || (parts[0] == 172 && (16...31).contains(parts[1]))
    }

    nonisolated static func parse(_ url: URL) -> Link? {
        guard ["stratoscan", "radome"].contains(url.scheme?.lowercased() ?? ""), url.host?.lowercased() == "setup",
              let items = URLComponents(url: url, resolvingAgainstBaseURL: false)?.queryItems else { return nil }
        func q(_ n: String) -> String? { items.first { $0.name == n }?.value }
        guard let c = q("c"), (4...32).contains(c.count) else { return nil }
        func addr(_ v: String?) -> String? { v.flatMap { isPrivateHost($0) ? $0 : nil } }
        let w = q("w").flatMap { (1...32).contains($0.utf8.count) ? $0 : nil }
        let k = q("k").flatMap { (8...63).contains($0.count) ? $0 : nil }
        let a = addr(q("a")), h = addr(q("h"))
        // A certificate that is named but not written as one makes the whole
        // link no link (2026-11-15). It used to count as naming none, which
        // let a damaged or altered code fall back to plain http.
        var f: String? = nil
        if let v = q("f") {
            guard let named = certificate(v) else { return nil }
            f = named
        }
        guard (w != nil && k != nil) || h != nil else { return nil }
        return Link(code: c, ssid: w, psk: k, address: w != nil ? a : nil, lan: w == nil ? h : nil, fingerprint: f)
    }

    /// A certificate's SHA-256 as a link writes it: 64 hex digits.
    nonisolated static func certificate(_ v: String) -> String? {
        v.count == 64 && v.allSatisfy({ $0.isASCII && $0.isHexDigit }) ? v.lowercased() : nil
    }

    /// A setup link whose f= is there but is not a certificate's SHA-256.
    /// parse() gives nil for it; this is so the owner can be told why.
    nonisolated static func namesBadCertificate(_ url: URL) -> Bool {
        guard ["stratoscan", "radome"].contains(url.scheme?.lowercased() ?? ""), url.host?.lowercased() == "setup",
              let f = URLComponents(url: url, resolvingAgainstBaseURL: false)?.queryItems?.first(where: { $0.name == "f" })
        else { return false }
        return certificate(f.value ?? "") == nil
    }

    /// What a link opened from outside the app is told when it names no
    /// certificate. It says what the rule is, and not that a certificate
    /// would show whose radar it is: it doesn't.
    nonisolated static let unpinnedRefusal = "A setup link opened from outside the app must name a radar's certificate, and that one doesn't. To set up a radar without one, scan the code on its own first screen from here: Settings › Paired radars › Scan a radar's code."

    /// What a link or scanned code is told when its certificate is not
    /// written as one.
    nonisolated static let badCertificateRefusal = "That setup code is damaged: the certificate in it isn't written as one, so nothing was sent. Scan the code on the radar's own first screen again."

    /// The question before setting up a radar that has no certificate, from
    /// a code scanned in the app.
    nonisolated static func unprotectedQuestion(onSetupNetwork: Bool) -> String {
        "Your WiFi password and the setup details will be sent to it unprotected, "
            + (onSetupNetwork ? "on its own setup network." : "on this network.")
    }

    /// A link opened from outside the app may start a setup only when it
    /// names a certificate (SR-06, 2026-11-15). Any page or message can open
    /// one, and without a certificate the setup would go in the clear to
    /// whatever answered at the address in it. The certificate keeps the
    /// setup private to whatever holds it; it does not show whose radar that
    /// is, which is why the question before it says so. A code scanned in the
    /// app's own scanner is read off a radar's screen on purpose, so a radar
    /// made before certificates can still be set up that way (scanned()).
    nonisolated static func mayStartFromOutside(_ l: Link) -> Bool { l.fingerprint != nil }

    /// Handles a link opened from outside the app. Returns false when it is
    /// not a setup link. One that names no certificate, or one not written
    /// as a certificate, is refused, in words; the rest wait for
    /// confirmPending(): see pendingLink.
    @discardableResult
    func handle(_ url: URL, pairing: PairingStore) -> Bool {
        guard let l = Self.parse(url) else {
            guard Self.namesBadCertificate(url) else { return false }
            pairing.message = Self.badCertificateRefusal
            return true
        }
        guard Self.mayStartFromOutside(l) else {
            pairing.message = Self.unpinnedRefusal
            return true
        }
        self.pairing = pairing
        pendingLink = l
        return true
    }

    func confirmPending() {
        guard let l = pendingLink, let p = pairing else { return }
        pendingLink = nil
        start(l, pairing: p)
    }

    /// A code read in the app's own scanner. Naming a certificate, it starts
    /// at once: scanning it was the yes. Naming none (a radar made before
    /// certificates), the owner is asked first, because the WiFi password
    /// then goes unprotected (2026-11-15). One whose certificate is not
    /// written as one is refused.
    func scanned(_ url: URL, pairing: PairingStore) {
        guard let l = Self.parse(url) else {
            if Self.namesBadCertificate(url) { pairing.message = Self.badCertificateRefusal }
            return
        }
        self.pairing = pairing
        if l.fingerprint == nil {
            unprotectedLink = l
        } else {
            start(l, pairing: pairing)
        }
    }

    func confirmUnprotected() {
        guard let l = unprotectedLink, let p = pairing else { return }
        unprotectedLink = nil
        start(l, pairing: p)
    }

    func start(_ l: Link, pairing: PairingStore) {
        self.pairing = pairing
        link = l
        session.finishTasksAndInvalidate()      // a session lets go of its delegate only then
        session = Self.session(pinnedTo: l.fingerprint)
        token = nil; unit = nil; hostname = nil; secret = nil
        networks = []; ssid = ""; psk = ""; name = ""
        wifiProblem = nil; stillWaiting = false
        rejoinDeclined = false; autoCheck = nil
        radarAddress = nil; passwordBusy = false; passwordChanged = false; passwordProblem = nil
        usePhoneLocation = false
        phoneResult = nil
        locationProblem = nil
        pendingAirport = nil
        radarLocated = false
        airportQuestion = nil
        settingsPlace = nil
        sharingWithRadar = false
        retakeFix = false
        sendHealthReports = true; healthAvailable = false; healthGiven = false; healthProblem = nil
        use = nil; usedHere = nil
        work?.cancel()
        run += 1
        work = Task { await connect() }
    }

    func cancel() {
        run += 1
        work?.cancel()
        work = nil
        airportQuestion = nil
        pendingAirport = nil
        retakeFix = false
        phoneResult = nil
        locationProblem = nil
        settingsPlace = nil
        healthAvailable = false; healthProblem = nil
        radarAddress = nil; passwordProblem = nil; passwordChanged = false
        if let s = link?.ssid { NEHotspotConfigurationManager.shared.removeConfiguration(forSSID: s) }
        link = nil
    }

    // MARK: - Steps

    /// 1-3: join, claim, and everything that needs no typing.
    private func connect() async {
        guard let l = link else { return }
        step = .joining
        detail = l.onSetupNetwork ? "Joining the radar's setup network…" : "Looking for the radar…"
        if let s = l.ssid, let k = l.psk {
            let cfg = NEHotspotConfiguration(ssid: s, passphrase: k, isWEP: false)
            cfg.joinOnce = true          // iOS goes back to the home WiFi by itself afterwards
            do {
                try await NEHotspotConfigurationManager.shared.apply(cfg)
            } catch let e as NSError where e.domain == NEHotspotConfigurationErrorDomain
                        && e.code == NEHotspotConfigurationError.alreadyAssociated.rawValue {
                // already on it
            } catch {
                return fail("Couldn't join \(s): \(error.localizedDescription). Join it in Settings › WiFi, then try again.")
            }
        }
        guard let first = await waitForHello(l.base, seconds: 40) else {
            return fail("The radar didn't answer at \(l.base). Is its screen showing the setup code?")
        }
        // A radar with a certificate is spoken to over https or not at all:
        // a link that failed to name it (as the first cut's permissions made
        // every link do, 2026-10-09) must not quietly send the passwords in
        // the clear.
        if l.fingerprint == nil && first.tls == true {
            return fail("This radar expects a secure setup, but the code didn't name its certificate. Scan the code on its screen again.")
        }
        guard !Task.isCancelled else { return }     // never claim for a setup that was canceled
        unit = first.unit
        hostname = Self.hostLabel(first.hostname)
        if first.claimed == true {
            return await resumeClaimed(first)
        }
        // Health reports first (#136): the question, then the claim with
        // its answer. A radar whose hello doesn't offer it (no health
        // reporting installed, or software from before #136) is claimed
        // straight away, as before.
        if first.health?.available == true {
            healthAvailable = true
            healthGiven = first.health?.given == true
        }
        // What the radar is for (#242), before that: asked only when the
        // radar takes it and this phone has not said, else sent as it is. A
        // radar from before the question offers nothing and is told nothing.
        if Use.asks(offered: first.uses, mine: Use.current) {
            step = .use
            return
        }
        use = Use.sent(offered: first.uses, mine: Use.current)
        if healthAvailable {
            step = .health
            return
        }
        await claim()
    }

    /// The answer to what the radar is for, or nil for Skip (#242): on to
    /// the health reports question, or the claim.
    func answerUse(_ answer: Use?) {
        guard step == .use, !busy else { return }
        use = answer
        usedHere = answer
        if healthAvailable {
            step = .health
            return
        }
        step = .claiming                 // at once, so a second tap finds no question
        work?.cancel()
        work = Task { await claim() }
    }

    /// The owner's answer to the health reports question: claim with it.
    func answerHealth() {
        guard step == .health, !busy else { return }
        healthProblem = nil
        step = .claiming                 // at once, so a second tap finds no question
        work?.cancel()
        work = Task { await claim() }
    }

    /// 2, the claim, and on to the name.
    private func claim() async {
        guard let l = link else { return }
        let mine = run
        step = .claiming
        detail = "Claiming the radar…"
        let password = Self.randomToken(18)
        var body: [String: Any] = ["claimCode": l.code, "password": password]
        if healthAvailable { body["healthReports"] = sendHealthReports }
        if let use { body["use"] = use.rawValue }
        // Who made the password (#142, 2026-12-13): this app, which keeps it
        // in the Keychain and never shows it, so the radar's screen can say
        // where it came from. A radar from before #142 ignores the field.
        body["source"] = "app"
        let use = use, here = usedHere       // another setup may begin meanwhile
        do {
            struct Claimed: Decodable { struct H: Decodable { let saved: Bool? }; let token: String; let health: H? }
            let r: Claimed = try await api("POST", "claim", body)
            token = r.token
            if let u = unit {
                AdminPassword.save(password, unit: u, certificate: l.fingerprint)
                told = (u, use, here)
            }
            if healthAvailable && r.health?.saved == false {
                healthProblem = "Health reports couldn\u{2019}t be saved; check them on the radar\u{2019}s screen under Device setup."
            }
        } catch let e as Failure where e.code == "health_unsaved" && healthAvailable {
            // Nothing was claimed: ask again, with why.
            guard mine == run, !Task.isCancelled else { return }
            healthProblem = e.message
            step = .health
            return
        } catch {
            return fail("The radar didn't accept the setup code: \(error.localizedDescription)")
        }
        guard mine == run else { return }

        step = .details
        await sendDetails()
        if let h = try? await hello(l.base) { name = h.name ?? "" }
        guard !Task.isCancelled else { return }
        step = .name
    }

    /// A radar this phone claimed earlier, whose WiFi join failed (#112,
    /// 2026-12-05): it is set up but still on its setup network. The admin
    /// password this phone made for it is used to sign in again, and the
    /// setup goes on at the WiFi step.
    ///
    /// Only to the very radar it was made for (#112 review, 2026-12-05): the
    /// password is kept with the certificate of the radar it claimed, and is
    /// sent only over a session pinned to that same certificate. The unit id
    /// is no proof: it comes from whatever answered, and anyone on the LAN
    /// can read the real radar's from its hello. Nor is the certificate in
    /// the link, which whoever made the link chose: a link naming their own
    /// certificate, from a host answering with the owner's unit id, used to
    /// be sent the owner's admin password. Now that certificate is not the
    /// one kept, so nothing is sent. A code read by the phone's camera, which
    /// arrives as an outside link, still resumes when it is the radar's own.
    private func resumeClaimed(_ first: Hello) async {
        guard let l = link else { return }
        let alreadySetUp = "This radar is already set up. To get its alerts, pair from its screen: Settings › Phone & Watch."
        guard let f = l.fingerprint, let u = first.unit,
              let saved = AdminPassword.load(unit: u, certificate: f) else {
            return fail(alreadySetUp)
        }
        step = .claiming
        detail = "Signing in to the radar again…"
        do {
            struct Signed: Decodable { let token: String }
            let r: Signed = try await api("POST", "login", ["password": saved])
            token = r.token
        } catch {
            return fail(alreadySetUp + " (The password this phone kept for it was not accepted: \(error.localizedDescription))")
        }
        guard !Task.isCancelled else { return }
        name = first.name ?? ""
        if let t = told, t.unit == u { use = t.use; usedHere = t.here }
        if let j = first.join, j.state == "failed", let m = j.message { wifiProblem = m }
        if l.onSetupNetwork {
            step = .wifi
            await scan()
        } else {
            let t = Task { await offerAndPair() }
            work = t
            await t.value
        }
    }

    /// Time zone and region: from the phone's settings. Nothing here says
    /// where the phone is.
    private func sendDetails() async {
        detail = "Setting the time zone…"
        let tz = TimeZone.current.identifier
        let country = Locale.current.region?.identifier
        var locale: [String: Any] = ["timezone": tz]
        if let c = country, c.count == 2 { locale["country"] = c }
        _ = try? await apiRaw("POST", "locale", locale)
    }

    /// The radar's location, from this phone's position. Only from
    /// saveName(), and only after the owner tapped "Use this phone's
    /// location" (SR-06; #109, 2026-12-04): iOS isn't asked for the position
    /// before that either. True when the radar took it, with phoneResult set
    /// for the name screen to show; false with locationProblem saying why
    /// and what to do instead (2026-11-15: this used to fail without a word).
    ///
    /// One fix, refused when it is coarser than 100 m or older than a
    /// minute (refusal(accuracy:age:)). It goes with source "phone" and no
    /// address: a position from GPS has none, and sending none drops any
    /// address the radar kept for its old place (#108), while the source
    /// lets the radar's settings say where the coordinates came from (#109).
    /// It goes only to the radar on this network, and is never logged.
    ///
    /// Nor is an airport set here (#107, 2026-12-04): this used to send the
    /// nearest straight after, which switched a radar that had a home
    /// airport without asking. A radar with none picks the nearest itself,
    /// and the owner is told so; one whose airport is now over 75 nm away
    /// gets a question, and a nearer one keeps it with the nearest offered,
    /// held for saveName() to put up once the owner has seen the result.
    private func sendPhoneLocation(stillWanted: () -> Bool) async -> Bool {
        detail = "Getting this phone's location…"
        defer { if stillWanted() { detail = "" } }
        let fix = await Self.oneLocation(timeout: 15)
        // the wait can be long: a setup canceled meanwhile sends nothing, and
        // never to whichever radar a new setup has turned to since
        guard stillWanted() else { return false }
        let loc: CLLocationCoordinate2D
        switch fix {
        case .success(let c): loc = c
        case .failure(let why):
            locationProblem = Self.refusalMessage(why)
            return false
        }
        detail = "Sending it to the radar…"
        var body: [String: Any] = ["lat": loc.latitude, "lon": loc.longitude]
        body["source"] = "phone"
        let data: Data
        do {
            data = try await apiRaw("POST", "location", body)
        } catch {
            guard stillWanted() else { return false }
            locationProblem = "The radar didn't take this phone's location: \(error.localizedDescription) Try again, or set it later on the radar's screen, under Settings."
            return false
        }
        guard stillWanted() else { return false }
        let answer = try? JSONDecoder().decode(Located.self, from: data)
        pendingAirport = answer.flatMap(Self.airportQuestion)
        // the radar's own echo of what it saved, else what was sent
        phoneResult = Self.phoneResult(lat: answer?.result?.lat ?? loc.latitude,
                                       lon: answer?.result?.lon ?? loc.longitude)
        return true
    }

    /// "Use this phone's location", the name screen's first choice (#109,
    /// 2026-12-04). The owner's tap is the only thing that turns it on.
    /// Tapped again once a result is showing, it takes a new fix.
    func useThisPhone() {
        guard link != nil, !busy, airportQuestion == nil else { return }
        // a result showing is kept until a new fix replaces it (#109,
        // 2026-12-04): sendPhoneLocation sets both only once the radar has
        // taken the new position
        retakeFix = phoneResult != nil
        locationProblem = nil
        usePhoneLocation = true
        Task { await saveName() }
    }

    /// "Set it later on the radar's screen", the other choice: nothing
    /// about where this phone is goes to the radar, and the setup goes on.
    func setLocationLater() {
        guard link != nil, !busy, airportQuestion == nil, phoneResult == nil else { return }
        usePhoneLocation = false
        locationProblem = nil
        Task { await saveName() }
    }

    /// 3, the name, then on to the WiFi (or straight to pairing). With the
    /// phone's location chosen it runs twice (#109, 2026-12-04): first it
    /// sends the position and stops on the result, so the owner sees where
    /// the radar was put; Continue runs it again, which puts up the airport
    /// question, if any, and goes on.
    func saveName() async {
        guard link != nil, airportQuestion == nil else { return }
        let mine = run
        busy = true
        defer { if mine == run { busy = false } }
        detail = ""
        let t = name.trimmingCharacters(in: .whitespacesAndNewlines)
        if !t.isEmpty { _ = try? await apiRaw("POST", "name", ["name": t]) }
        guard mine == run else { return }
        if usePhoneLocation {
            if phoneResult == nil || retakeFix {
                let retake = retakeFix
                retakeFix = false
                let located = await sendPhoneLocation(stillWanted: { [weak self] in self?.run == mine })
                guard mine == run else { return }
                // taken: the result, and Continue; refused: the choices
                // again, with why. A refused second try leaves the radar where
                // the first one put it (#109, 2026-12-04), so its result,
                // Continue and its airport question all stay, and the owner
                // is told the earlier position is still the radar's.
                if located {
                    radarLocated = true
                } else if retake {
                    locationProblem = (locationProblem ?? "") + " The radar keeps the position from before; Continue goes on with it."
                } else {
                    usePhoneLocation = false
                }
                return
            }
            airportQuestion = pendingAirport
            pendingAirport = nil
            guard airportQuestion == nil else { return }    // answerAirport(_:) carries on
        }
        await afterName(mine)
    }

    /// The owner's answer to airportQuestion: an airport's code to switch
    /// to, or nil to keep the one the radar has (#107, 2026-12-04). Not
    /// async, so a dialog that closes on a button both calls this and is
    /// dismissed without asking twice: the first answer wins.
    func answerAirport(_ code: String?) {
        guard airportQuestion != nil else { return }
        airportQuestion = nil
        let mine = run
        busy = true
        work = Task {
            defer { if mine == run { busy = false } }
            if let c = code { _ = try? await apiRaw("POST", "airport", ["code": c]) }
            guard mine == run, !Task.isCancelled else { return }
            await afterName(mine)
        }
    }

    /// The rest of the name step, once any airport question is answered.
    private func afterName(_ mine: Int) async {
        guard let l = link else { return }
        await readPlace()
        guard mine == run else { return }
        let h = try? await hello(l.base)
        guard mine == run else { return }
        if let n = h?.name { name = n }
        if l.onSetupNetwork {
            step = .wifi
            await scan()
        } else {
            let t = Task { await offerAndPair() }
            work = t
            await t.value
        }
    }

    /// The radar's location, its address and its airport, for the Done step
    /// (#108, 2026-12-04). Read now, with the setup session, since once the
    /// radar has left its setup network the phone can no longer ask it.
    private func readPlace() async {
        struct Status: Decodable {
            struct Location: Decodable { let lat: Double; let lon: Double; let address: String?; let source: String? }
            struct Airport: Decodable { let code: String? }
            let location: Location?
            let airport: Airport?
        }
        guard let s: Status = try? await api("GET", "status", [:]), let loc = s.location else {
            settingsPlace = nil
            return
        }
        let address = loc.address?.trimmingCharacters(in: .whitespacesAndNewlines)
        settingsPlace = SettingsPlace(lat: loc.lat, lon: loc.lon,
                                address: address?.isEmpty == false ? address : nil,
                                fromPhone: loc.source == "phone",
                                airport: s.airport?.code)
    }

    /// The Done step's switch: whether the radar just set up is told where
    /// this phone is. It is the per-radar setting in Settings › Paired radars.
    func sharePhoneLocation(_ on: Bool) {
        guard let u = unit, let store = pairing else { return }
        store.setShareLocation(on, unit: u)
        sharingWithRadar = store.radars.first(where: { $0.unit == u })?.shareLocation != false
    }

    func scan() async {
        busy = true
        defer { busy = false }
        struct Scan: Decodable { let result: [Network]? }
        if let r: Scan = try? await api("POST", "wifi/scan", [:]) {
            networks = (r.result ?? []).filter { !$0.ssid.isEmpty }
        }
    }

    /// 4: the radar joins the home WiFi, and the phone goes back to it.
    func join() async {
        guard let l = link, !ssid.isEmpty else { return }
        // A secured network with no password would only fail on the radar a
        // minute later, with the phone off its setup network (#112, 2026-12-05).
        if psk.isEmpty, networks.first(where: { $0.ssid == ssid })?.secured == true {
            wifiProblem = "Type the WiFi password for \(ssid)."
            return
        }
        wifiProblem = nil
        stillWaiting = false
        let s = Self.randomToken(16)
        secret = s
        busy = true
        do {
            _ = try await apiRaw("POST", "setup/join", ["ssid": ssid, "psk": psk, "secretHash": Self.sha256(s)])
        } catch {
            busy = false
            return fail("The radar didn't take that: \(error.localizedDescription)")
        }
        busy = false
        step = .switching
        detail = "The radar is joining \(ssid). Your phone goes back to its own WiFi…"
        if let w = l.ssid { NEHotspotConfigurationManager.shared.removeConfiguration(forSSID: w) }
        let t = Task {
            try? await Task.sleep(for: .seconds(8))
            await pair()
        }
        work = t
        await t.value
    }

    /// Already online (Ethernet): offer the code now, then pair.
    private func offerAndPair() async {
        let s = Self.randomToken(16)
        secret = s
        do {
            _ = try await apiRaw("POST", "setup/offer", ["secretHash": Self.sha256(s)])
        } catch {
            return fail("The radar couldn't reach the StratoScan service: \(error.localizedDescription)")
        }
        await pair()
    }

    /// How long the phone waits for the radar to come online after a join
    /// (#112, 2026-12-05): a join takes up to a minute, longer when the radar
    /// has to wait for its router or reset its WiFi chip, and the relay then
    /// needs the radar's offer. "Still waiting" and a Retry come after
    /// stillWaitingAfter seconds.
    nonisolated static let pairWait: TimeInterval = 420
    nonisolated static let stillWaitingAfter: TimeInterval = 60
    /// The wait's own look at the radar (#140, 2026-12-13): first at
    /// firstRadarCheck seconds, then every radarCheckEvery. A radar whose
    /// join failed is back on its setup network with no internet, so the
    /// relay never hears of it, and asking only the relay ran the whole
    /// seven minutes out. Each look tries the home network first; every
    /// other one (rejoinEvery) also rejoins the setup network, since each
    /// rejoin is a question from iOS, and three over the wait cover a radar
    /// that takes five minutes to give up and bring it back.
    nonisolated static let firstRadarCheck: TimeInterval = 90
    nonisolated static let radarCheckEvery: TimeInterval = 60
    nonisolated static let rejoinEvery = 2

    /// The words while waiting past a minute (#140, 2026-12-13): the app
    /// looks by itself now, so Retry is no longer the only way to find out.
    /// They say how often each look happens (rejoinEvery) and that iOS will
    /// ask to join the radar's network (#140 review, 2026-12-13): a question
    /// that comes unannounced is easily declined, and a no ends the wait's
    /// own looks on the setup network.
    nonisolated static let stillWaitingText = "Still waiting. Check on the radar: its screen says when it has joined. Every minute or so this phone looks for it on your WiFi, and every couple of minutes on its setup network in case it couldn't join: when iOS asks to join the radar's network, say Join. Retry looks now."

    /// 5: pair with the secret only this phone holds. The radar offers its
    /// hash once it's online, so until then the relay says "not yet". From
    /// firstRadarCheck on, the radar itself is looked at too (#140): a join
    /// that failed goes back to the WiFi step with the radar's reason, as
    /// Retry does, instead of waiting out the clock.
    private func pair() async {
        guard let u = unit, let s = secret, let store = pairing else {
            return fail("Something went missing during setup. Start again from the radar's screen.")
        }
        let asked = usedHere            // this setup's, should another begin meanwhile
        step = .pairing
        detail = "Waiting for the radar to come online…"
        let relay = RelayClient()
        let started = Date()
        let deadline = started.addingTimeInterval(Self.pairWait)
        var nextCheck = started.addingTimeInterval(Self.firstRadarCheck)
        var checks = 0
        var lastError = ""
        while Date() < deadline, !Task.isCancelled, step == .pairing {
            if !stillWaiting, Date().timeIntervalSince(started) > Self.stillWaitingAfter {
                stillWaiting = true
                detail = Self.stillWaitingText
            }
            // Only after a join from the setup network: a radar already on
            // Ethernet has no setup network to look on. Not while the
            // owner's own Retry is looking.
            if link?.onSetupNetwork == true, Date() >= nextCheck, !retrying {
                autoCheck = checks % Self.rejoinEvery == 0 && !rejoinDeclined ? .homeThenSetupNetwork : .homeNetworkOnly
                checks += 1
                await retryFromRadar()
                nextCheck = Date().addingTimeInterval(Self.radarCheckEvery)
                // the join failed: retryFromRadar has put up the WiFi step
                guard step == .pairing, !Task.isCancelled else { return }
            }
            do {
                try await relay.pair(unit: u, secret: s, name: PhoneName.current)
                // paired at the relay: the phone keeps it even if canceled now
                store.adopt(unit: u, name: PairingStore.cleanName(name) ?? "StratoScan", host: nil, asked: asked)
                if told?.unit == u { told = nil }
                sharingWithRadar = store.radars.first(where: { $0.unit == u })?.shareLocation != false
                if !Task.isCancelled { await find() }
                return
            } catch {
                lastError = error.localizedDescription
                try? await Task.sleep(for: .seconds(5))
            }
        }
        // Retry may have put up the WiFi step meanwhile: not a failure.
        guard step == .pairing else { return }
        let net = ssid.isEmpty ? "the network" : ssid
        fail("The radar didn't come online on \(net). Retry, or finish on the radar's screen: Settings › Device setup › Wi-Fi. (\(lastError))")
    }

    /// The radar's hello at the places homeCandidates allows, if it answers
    /// there by its own id (#140, 2026-12-13). No question from iOS.
    ///
    /// An answer is not proof that the radar is on the home network
    /// (#140 review, 2026-12-13): "<host>.local" answers over the radar's
    /// setup network too, with the same id and certificate, and the phone
    /// can be on that network when the owner said Join to an earlier look's
    /// question. So the hello is handed back for its join state to be read.
    private func radarOnHomeNetwork() async -> Hello? {
        for host in Self.homeCandidates(hostname: hostname, lan: link?.lan) {
            if let h = try? await hello("\(scheme)://\(host)", timeout: 3), h.unit == unit { return h }
            if Task.isCancelled { return nil }
        }
        return nil
    }

    /// Leaves the radar's setup network for the home WiFi again (#140,
    /// 2026-12-13): the relay, which the wait asks, is reachable only there.
    private func leaveSetupNetwork() {
        if let w = link?.ssid { NEHotspotConfigurationManager.shared.removeConfiguration(forSSID: w) }
    }

    /// Retry while waiting for the radar (#112, 2026-12-05): rejoin its setup
    /// network and ask how its join went. If it failed, back to the WiFi step
    /// with the network kept, the password cleared and the radar's reason
    /// shown; if it is still joining or has joined, the wait goes on.
    ///
    /// Since #140 (2026-12-13) the wait runs this by itself too (autoCheck),
    /// and it looks on the home network first, which needs no question from
    /// iOS: a radar found there has joined, and the wait goes on for the
    /// relay. The rejoin is not awaited before the radar is asked: iOS's
    /// question, or a setup network that isn't there, must not hold the wait
    /// (an unanswered question never returns). A no to it stops the wait's
    /// own rejoins. Unless the join failed, the phone then leaves the setup
    /// network again, so it is back where the relay can be reached.
    func retryFromRadar() async {
        let automatic = autoCheck
        autoCheck = nil
        guard let l = link, !retrying else { return }
        retrying = true
        defer { retrying = false }
        if automatic == nil { detail = "Looking for the radar on your WiFi…" }
        // A radar that answers and has not failed its join is on the home
        // network, or still joining: the phone leaves the setup network in
        // case a Join to an earlier look's question put it there, since the
        // relay is reachable only from home (#140 review, 2026-12-13). One
        // that answers with a failed join answered over its setup network,
        // and goes to the failed path below like any other.
        let atHome = await radarOnHomeNetwork()
        if let h = atHome, h.join?.state != "failed" {
            leaveSetupNetwork()
            detail = h.join?.state == "joining"
                ? "The radar is still joining. Waiting…"
                : "The radar is on your WiFi. Waiting for it to reach the StratoScan service…"
            return
        }
        var answer = atHome
        if answer == nil {
            // Nothing at home, and this look stops there: off the setup
            // network too, for the same reason (#140 review, 2026-12-13).
            guard automatic != .homeNetworkOnly, !Task.isCancelled else {
                leaveSetupNetwork()
                return
            }
            detail = "Looking for the radar's setup network…"
            if let s = l.ssid, let k = l.psk {
                let cfg = NEHotspotConfiguration(ssid: s, passphrase: k, isWEP: false)
                cfg.joinOnce = true
                Task { [weak self] in
                    do {
                        try await NEHotspotConfigurationManager.shared.apply(cfg)
                        // answered only after the look gave up: go home again
                        if let self, !self.retrying, self.step == .pairing { self.leaveSetupNetwork() }
                    } catch let e as NSError where e.domain == NEHotspotConfigurationErrorDomain
                                && e.code == NEHotspotConfigurationError.userDenied.rawValue {
                        self?.rejoinDeclined = true
                    } catch {}
                }
            }
            guard let w = await waitForHello(l.base, seconds: 30) else {
                leaveSetupNetwork()
                guard step == .pairing else { return }
                // Not back yet is not the same as joined (#112 review,
                // 2026-12-05): a join whose WiFi chip has to be reset takes two
                // to five minutes before the setup network comes back, if it
                // fails. The wait goes on, and Retry stays.
                detail = rejoinDeclined
                    ? "This phone didn't join the radar's setup network, so it can't ask the radar how its join went. Still waiting; Retry asks again."
                    : "The radar's setup network isn't back yet: it may still be trying \(ssid.isEmpty ? "your WiFi" : ssid), which can take up to about five minutes if it has to reset its WiFi. Still waiting; this phone looks again in a minute or two, or Retry if its screen says it couldn't join."
                return
            }
            answer = w
        }
        guard let h = answer else { return }
        if let j = h.join, j.state == "failed" {
            // The owner's Retry stops the wait; the wait's own check is the
            // wait, which ends when it finds the step changed.
            if automatic == nil {
                work?.cancel()
                work = nil
            }
            stillWaiting = false
            psk = ""
            wifiProblem = j.message ?? "The radar couldn't join that network."
            step = .wifi
            await scan()
            return
        }
        leaveSetupNetwork()
        guard step == .pairing else { return }
        detail = h.join?.state == "joining" ? "The radar is still joining. Waiting…" : "Still waiting for the radar to come online…"
    }

    /// A host name as a radar's hello may give it: one DNS label, which is
    /// letters, digits and hyphens, 1 to 63 of them, not starting or ending
    /// with a hyphen. Anything else is dropped (2026-11-15): the name is put
    /// into an address the phone then asks and keeps, and the hello comes
    /// from whatever answered, so a name with a dot, a slash, an @ or a colon
    /// could have pointed the phone somewhere else.
    nonisolated static func hostLabel(_ v: String?) -> String? {
        guard let v, (1...63).contains(v.utf8.count), !v.hasPrefix("-"), !v.hasSuffix("-"),
              v.utf8.allSatisfy({ (48...57).contains($0) || (65...90).contains($0) || (97...122).contains($0) || $0 == 45 })
        else { return nil }
        return v
    }

    /// Where the radar may be looked for on the home network once paired:
    /// "<host label>.local" from its hello, and the link's own LAN address.
    /// Each is that .local name or passes isPrivateHost; nothing else is
    /// asked, or kept as the radar's address.
    nonisolated static func homeCandidates(hostname: String?, lan: String?) -> [String] {
        let local = hostLabel(hostname).map { "\($0).local" }
        return [local, lan].compactMap { $0 }.filter { $0 == local || isPrivateHost($0) }
    }

    /// 6: find it on the home network, so the radar view can use it. With
    /// nowhere allowed to look (homeCandidates), the home address stays
    /// unset and the radar is paired all the same.
    private func find() async {
        step = .finding
        detail = "Finding the radar on your WiFi…"
        // The Done step says what the pairing's own message would, and that
        // message is an alert under these screens: not left to come up after.
        pairing?.message = nil
        let candidates = Self.homeCandidates(hostname: hostname, lan: link?.lan)
        let deadline = Date().addingTimeInterval(candidates.isEmpty ? 0 : 60)
        while Date() < deadline, !Task.isCancelled {
            for host in candidates {
                if let h = try? await hello("\(scheme)://\(host)", timeout: 3), h.unit == unit, !Task.isCancelled {
                    pairing?.setHost(host, unit: unit ?? "")
                    // for the Done step's "Choose a password" (#142): only
                    // over the session pinned to the radar's certificate
                    if link?.fingerprint != nil { radarAddress = "\(scheme)://\(host)" }
                    if APIConfig.baseURL == APIConfig.defaultBaseURL { APIConfig.baseURL = "http://\(host)" }
                    Endpoint.shared.invalidate()
                    detail = ""
                    step = .done
                    return
                }
            }
            try? await Task.sleep(for: .seconds(3))
        }
        guard !Task.isCancelled else { return }
        // Paired anyway: alerts work. The radar view can be pointed at it later.
        step = .done
        detail = "Paired, but your phone couldn't find the radar on this WiFi yet. Alerts will still come; the radar view finds it next time it's on the same network."
    }

    /// The setup page's password (#142, 2026-12-13). The claim made one
    /// that only this phone's Keychain holds, and the radar's setup web page
    /// is locked behind it: the owner could never sign in there. "Choose a
    /// password" signs in with the kept one and changes it to the owner's,
    /// which is then kept in its place.
    ///
    /// Only to the very radar it was kept for, as resumeClaimed: the kept
    /// password is read only for the certificate this setup's session is
    /// pinned to, and sent only to the address where that radar answered by
    /// its own id (radarAddress), over that session. A radar with no
    /// certificate keeps none to read, and is not offered this.
    nonisolated static let passwordLength = 8...128
    nonisolated static let keptPasswordRefused = "The radar didn't accept the password this phone kept for it, so this phone has forgotten it. Set one on the radar's own screen: Device setup › Admin password."

    func choosePassword(_ new: String) async {
        guard let l = link, let f = l.fingerprint, let u = unit, let at = radarAddress, !passwordBusy else { return }
        passwordProblem = nil
        passwordChanged = false
        // Counted as the radar counts it, in code points (#142 review,
        // 2026-12-13): Swift's count is graphemes, so an emoji sequence
        // could pass here and be refused there as "weak".
        guard Self.passwordLength.contains(new.unicodeScalars.count) else {
            passwordProblem = "Use 8 to 128 characters."
            return
        }
        guard let kept = AdminPassword.load(unit: u, certificate: f) else {
            passwordProblem = "This phone doesn't have the radar's password any more. Set one on the radar's own screen: Device setup › Admin password."
            return
        }
        passwordBusy = true
        defer { passwordBusy = false }
        do {
            struct Signed: Decodable { let token: String }
            let r: Signed = try await api("POST", "login", ["password": kept], at: at)
            token = r.token
            _ = try await apiRaw("POST", "password", ["currentPassword": kept, "newPassword": new], at: at)
            AdminPassword.save(new, unit: u, certificate: l.fingerprint)
            passwordChanged = true
        } catch let e as Failure where e.code == "bad_password" {
            // changed on the radar since: the kept one is no use to anyone
            AdminPassword.forget(unit: u)
            passwordProblem = Self.keptPasswordRefused
        } catch {
            passwordProblem = "The radar didn't take it: \(error.localizedDescription)"
        }
    }

    private func fail(_ why: String) {
        busy = false
        guard !Task.isCancelled else { return }     // canceled: nothing to say
        step = .failed(why)
    }

    // MARK: - The radar's setup API

    struct Hello: Decodable {
        let claimed: Bool?
        let name: String?
        let unit: String?
        let hostname: String?
        /// The radar has a certificate for the setup flow (2026-10-09).
        let tls: Bool?
        /// How the radar's last WiFi join went (#112, 2026-12-05): its state
        /// (joining, ok, failed) and, when it failed, why, never the network.
        let join: Join?
        /// Before setup only (#136): whether first setup asks about health
        /// reports, and whether this is a given radar (#135).
        let health: HealthOffer?
        /// Before setup only (#242): the uses this radar can be told, by id.
        let uses: [String]?
    }

    struct HealthOffer: Decodable {
        let available: Bool?
        let given: Bool?
    }

    struct Join: Decodable {
        let state: String?
        let code: String?
        let message: String?
    }

    /// Accepts the radar's own certificate and nothing else when the link
    /// named one, whatever the system makes of a self-signed certificate; a
    /// link without one leaves the system to judge (it never sees https).
    private final class Pinned: NSObject, URLSessionDelegate {
        let fingerprint: String
        init(_ fingerprint: String) { self.fingerprint = fingerprint }
        func urlSession(_ session: URLSession, didReceive challenge: URLAuthenticationChallenge) async
            -> (URLSession.AuthChallengeDisposition, URLCredential?) {
            guard challenge.protectionSpace.authenticationMethod == NSURLAuthenticationMethodServerTrust,
                  let trust = challenge.protectionSpace.serverTrust else { return (.performDefaultHandling, nil) }
            guard let leaf = (SecTrustCopyCertificateChain(trust) as? [SecCertificate])?.first else {
                return (.cancelAuthenticationChallenge, nil)
            }
            let got = SHA256.hash(data: SecCertificateCopyData(leaf) as Data).map { String(format: "%02x", $0) }.joined()
            return got == fingerprint ? (.useCredential, URLCredential(trust: trust)) : (.cancelAuthenticationChallenge, nil)
        }
    }
    private var session = RadarSetup.session(pinnedTo: nil)
    private var scheme: String { link?.fingerprint == nil ? "http" : "https" }

    /// Every setup call is given up in the end (#86, 2026-10-26), not only
    /// when it goes quiet: 75 s in all, past the slowest call's own limit.
    nonisolated private static func session(pinnedTo fingerprint: String?) -> URLSession {
        let c = URLSessionConfiguration.ephemeral
        c.timeoutIntervalForResource = 75
        return URLSession(configuration: c, delegate: fingerprint.map { Pinned($0) }, delegateQueue: nil)
    }

    private func hello(_ base: String, timeout: TimeInterval = 4) async throws -> Hello {
        guard let url = URL(string: base + "/setup/api/hello") else { throw URLError(.badURL) }
        let (data, resp) = try await session.data(for: URLRequest(url: url, timeoutInterval: timeout))
        guard (resp as? HTTPURLResponse)?.statusCode == 200 else { throw URLError(.badServerResponse) }
        return try JSONDecoder().decode(Hello.self, from: data)
    }

    private func waitForHello(_ base: String, seconds: TimeInterval) async -> Hello? {
        let deadline = Date().addingTimeInterval(seconds)
        while Date() < deadline, !Task.isCancelled {
            if let h = try? await hello(base, timeout: 3) { return h }
            try? await Task.sleep(for: .seconds(2))
        }
        return nil
    }

    struct Failure: LocalizedError {
        let message: String
        var code: String? = nil
        var errorDescription: String? { message }
    }

    /// `at` is where the radar answers when not at the link's own address:
    /// the home network, once it has left its setup network (#142).
    @discardableResult
    private func apiRaw(_ method: String, _ path: String, _ body: [String: Any], at: String? = nil) async throws -> Data {
        guard let l = link, let url = URL(string: (at ?? l.base) + "/setup/api/" + path) else { throw URLError(.badURL) }
        // A WiFi scan takes the radar up to about 50 s. Everything else takes
        // a few seconds; 30 at most, or a setup network that has gone (iOS
        // drops it when the app is put away) held each step a minute (#86).
        var req = URLRequest(url: url, timeoutInterval: path == "wifi/scan" ? 60 : 30)
        req.httpMethod = method
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        if let t = token { req.setValue("Bearer \(t)", forHTTPHeaderField: "Authorization") }
        // a GET carries no body: URLSession refuses one (status, #108)
        if method != "GET" { req.httpBody = try JSONSerialization.data(withJSONObject: body) }
        let (data, resp) = try await session.data(for: req)
        let status = (resp as? HTTPURLResponse)?.statusCode ?? 0
        guard (200..<300).contains(status) else {
            struct E: Decodable { struct M: Decodable { let message: String?; let code: String? }; let error: M? }
            let e = (try? JSONDecoder().decode(E.self, from: data))?.error
            throw Failure(message: e?.message ?? "HTTP \(status)", code: e?.code)
        }
        return data
    }

    private func api<T: Decodable>(_ method: String, _ path: String, _ body: [String: Any], at: String? = nil) async throws -> T {
        try JSONDecoder().decode(T.self, from: try await apiRaw(method, path, body, at: at))
    }

    // MARK: - Helpers

    nonisolated static func randomToken(_ bytes: Int) -> String {
        var b = [UInt8](repeating: 0, count: bytes)
        _ = SecRandomCopyBytes(kSecRandomDefault, bytes, &b)
        return Data(b).base64urlString
    }

    nonisolated static func sha256(_ s: String) -> String {
        SHA256.hash(data: Data(s.utf8)).map { String(format: "%02x", $0) }.joined()
    }

    /// iOS's question about location, and the owner's answer to it.
    private final class PermissionWait: NSObject, CLLocationManagerDelegate {
        private let manager = CLLocationManager()
        private var waiting: CheckedContinuation<Void, Never>?

        /// The permission as it stands, after asking when it was never asked.
        @MainActor func answer() async -> CLAuthorizationStatus {
            if manager.authorizationStatus == .notDetermined {
                await withCheckedContinuation { (c: CheckedContinuation<Void, Never>) in
                    waiting = c
                    manager.delegate = self
                    manager.requestWhenInUseAuthorization()
                }
            }
            return manager.authorizationStatus
        }

        /// Whether fixes will be precise (#109, 2026-12-04). With Precise
        /// Location off for the app, iOS gives positions a kilometer or more
        /// out, so the owner is asked once, for this setup only, through the
        /// RadarSetup purpose in Info.plist; still off, there's no point
        /// waiting for a fix.
        @MainActor func precise() async -> Bool {
            if manager.accuracyAuthorization == .fullAccuracy { return true }
            await withCheckedContinuation { (c: CheckedContinuation<Void, Never>) in
                manager.requestTemporaryFullAccuracyAuthorization(withPurposeKey: "RadarSetup") { _ in c.resume() }
            }
            return manager.accuracyAuthorization == .fullAccuracy
        }

        nonisolated func locationManagerDidChangeAuthorization(_ m: CLLocationManager) {
            Task { @MainActor in
                guard self.manager.authorizationStatus != .notDetermined, let c = self.waiting else { return }
                self.waiting = nil
                c.resume()
            }
        }
    }

    /// One position good enough for the radar, or why there is none. The
    /// time allowed starts once the owner has answered iOS's question
    /// (2026-11-15): it used to run while the question was still on screen,
    /// so a slow answer gave no position. The first fix within 100 m and a
    /// minute old is taken (#109, 2026-12-04); fixes before it (a cached or
    /// a cell-tower one) are passed over, and if none comes in time the
    /// last one's fault is the answer.
    private static func oneLocation(timeout: TimeInterval) async -> Result<CLLocationCoordinate2D, FixRefusal> {
        let permission = PermissionWait()
        let status = await permission.answer()
        guard status == .authorizedWhenInUse || status == .authorizedAlways else { return .failure(.notAllowed) }
        guard await permission.precise() else { return .failure(.notPrecise) }
        let last = LastRefusal()
        let got = await withTaskGroup(of: CLLocationCoordinate2D?.self) { group in
            group.addTask {
                do {
                    for try await u in CLLocationUpdate.liveUpdates() {
                        guard let l = u.location else { continue }
                        if let why = refusal(accuracy: l.horizontalAccuracy, age: -l.timestamp.timeIntervalSinceNow) {
                            last.set(why)
                            continue
                        }
                        return l.coordinate
                    }
                } catch {}
                return nil
            }
            group.addTask {
                try? await Task.sleep(for: .seconds(timeout))
                return nil
            }
            let first = await group.next() ?? nil
            group.cancelAll()
            return first
        }
        return got.map { .success($0) } ?? .failure(last.get())
    }

    /// The fault of the last fix passed over, read once the time is up.
    private final class LastRefusal: @unchecked Sendable {
        private let lock = NSLock()
        private var value = FixRefusal.noFix
        func set(_ v: FixRefusal) { lock.lock(); value = v; lock.unlock() }
        func get() -> FixRefusal { lock.lock(); defer { lock.unlock() }; return value }
    }
}

/// The radar's admin password, made by the app at setup and kept on this
/// phone, so the owner can sign in to its setup page later. Kept with the
/// SHA-256 of the certificate the radar showed when it was claimed (#112
/// review, 2026-12-05), and given back only for that same certificate: a
/// unit id anyone on the LAN can read, and a password given out by unit id
/// alone went to whatever claimed that id.
enum AdminPassword {
    private static let service = "stratoscan.radar.admin"

    static func save(_ password: String, unit: String, certificate: String?) {
        let base: [String: Any] = [kSecClass as String: kSecClassGenericPassword,
                                   kSecAttrService as String: service,
                                   kSecAttrAccount as String: unit]
        SecItemDelete(base as CFDictionary)
        var item = base
        item[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
        item[kSecValueData as String] = Data(password.utf8)
        item[kSecAttrGeneric as String] = Data((certificate ?? "").lowercased().utf8)
        SecItemAdd(item as CFDictionary, nil)
    }

    /// Drops the password kept for `unit` (#142, 2026-12-13), when the
    /// radar no longer accepts it.
    static func forget(unit: String) {
        SecItemDelete([kSecClass as String: kSecClassGenericPassword,
                       kSecAttrService as String: service,
                       kSecAttrAccount as String: unit] as CFDictionary)
    }

    /// The password kept for `unit`, only when it was kept for the radar
    /// with this certificate. One kept before certificates were kept with
    /// it, or for a radar with none, is never given back here.
    static func load(unit: String, certificate: String) -> String? {
        let want = certificate.lowercased()
        guard !want.isEmpty else { return nil }
        let q: [String: Any] = [kSecClass as String: kSecClassGenericPassword,
                                kSecAttrService as String: service,
                                kSecAttrAccount as String: unit,
                                kSecReturnData as String: true,
                                kSecReturnAttributes as String: true]
        var out: CFTypeRef?
        guard SecItemCopyMatching(q as CFDictionary, &out) == errSecSuccess,
              let item = out as? [String: Any],
              let kept = item[kSecAttrGeneric as String] as? Data,
              String(data: kept, encoding: .utf8) == want,
              let d = item[kSecValueData as String] as? Data else { return nil }
        return String(data: d, encoding: .utf8)
    }
}
