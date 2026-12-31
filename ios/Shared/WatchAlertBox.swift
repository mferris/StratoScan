import CryptoKit
import Foundation

/// The two sealed messages of watch alerts (#158), the phone's side.
///
/// The phone signs its watch list and seals it to one radar, which it leaves
/// on the relay; that radar answers with an alert sealed to this phone. The
/// relay carries both and can read neither. The radar's side is
/// deploy/watchbox.py, which draws the format out;
/// tests/fixtures/watch-seal.json holds both to the same bytes.
///
/// A blob is base64url(0x01 | ephemeral X25519 public key (32) |
/// ChaCha20-Poly1305 combined box: nonce (12), ciphertext, tag (16)). The key
/// is HKDF-SHA256 of the shared secret, with the message's own info string,
/// the ephemeral key and the recipient's key. Both messages are padded with
/// spaces, so a blob's length does not say what is in it.
///
/// Its types are its own, never the app's `Watch`: what is left out of them
/// (the note, all of the schedule but its two times, a saved place, its name)
/// cannot be sent by mistake. WatchListReporter seals the list, and WatchAlertInbox opens the
/// alerts. It asks no network and logs nothing.
enum WatchAlertBox {
    static let format: UInt8 = 1
    static let listInfo = Data("stratoscan-watch-list-v1".utf8)
    static let alertInfo = Data("stratoscan-watch-alert-v1".utf8)
    static let listSigContext = "stratoscan-watch-list-sig-v1\n"
    static let proofContext = "stratoscan-pair-proof-v1\n"
    static let listBlock = 2_048
    static let listMax = 16_384
    static let listMostWatches = 20
    /// How long a list is good for. The radar holds it to this.
    static let listLifeS = 604_800
    static let alertSize = 512
    /// 512 bytes and the seal, in base64url.
    static let alertChars = 764
    static let authBytes = 32
    /// The flights and aircraft added at the radar's own screen, always this long.
    static let shownInfo = Data("stratoscan-radar-flights-v1".utf8)
    static let shownSize = 6_144
    static let shownChars = 8_274
    static let shownMost = 20
    static let goneMost = 40

    enum Failure: Error, Equatable { case tooLong, tooMany, cannotSeal }

    // ---- the list, phone to radar -------------------------------------------

    /// What the radar is told to look for.
    struct List: Encodable, Equatable {
        let v = 1
        /// Always later than the last list's.
        let at: Int
        let until: Int
        var alert: To
        var test: Test?
        var watches: [Entry]
        /// Flights and aircraft added at the radar's screen that the person
        /// took off here (#212). Even when empty it tells the radar that this
        /// app shows such flights.
        var gone: [UUID]?
        /// That this phone read the radar's own pairing code (`proof`). Empty
        /// when it has no key from one: the radar then says to scan it.
        var proof: String?

        /// Aircraft and types saved at the radar's screen that the person
        /// wants to be told of. Beside the watches, where an older radar
        /// passes them over. Goes even when empty, with `gone`: it tells the
        /// radar that this app shows what was saved there.
        var nears: [Near]?

        init(at: Int, alert: To, test: Test? = nil, watches: [Entry], gone: [UUID]? = nil, nears: [Near] = [], proof: String? = nil) {
            self.at = at; until = at + WatchAlertBox.listLifeS
            self.alert = alert; self.test = test; self.watches = watches; self.gone = gone; self.proof = proof
            self.nears = gone == nil && nears.isEmpty ? nil : nears
        }

        private enum CodingKeys: String, CodingKey { case v, at, until, alert, test, watches, gone, nears, proof }

        /// One of them, by the radar's own id: what it is and how near is
        /// near are the radar's to say.
        struct Near: Encodable, Equatable {
            var id: UUID
            var own: UUID
            /// As an entry's.
            var secret: Data
        }

        /// Who an alert is sealed to.
        struct To: Encodable, Equatable {
            let pub: String
            let auth: String
        }

        /// The test alert asked for.
        struct Test: Encodable, Equatable {
            var key: String
            var at: Int
        }

        struct Entry: Encodable, Equatable {
            var id: UUID
            var created: Int
            /// Flights only.
            var expires: Int?
            var target: Target
            /// Aircraft only.
            var place: Place?
            var moments: [String]
            /// 32 bytes, in standard base64.
            var secret: Data
            var matched: Matched?
            /// Flights only, when the phone has both.
            var schedule: Schedule?
            /// True when the radar's screen may show it (#168).
            /// Never sent as false: a radar takes a missing one for no.
            var show: Bool? = nil
            /// Flights only: the one added at the radar's screen that this
            /// follows. It ends when that one does.
            var own: UUID? = nil
        }

        /// The airline's departure and arrival, so the radar knows which
        /// day's flight it hears. Nothing else of the schedule has a place here.
        struct Schedule: Encodable, Equatable {
            var from: End
            var to: End
            /// When the radar must delete them.
            var until: Int

            struct End: Encodable, Equatable {
                var sched: Int
            }
        }

        struct Target: Encodable, Equatable {
            var kind: String
            var number: String?
            var date: String?
            var dateIs: String?
            var callsign: String?
            var hex: String?
            var reg: String?
        }

        /// `radar` or `me`. How near the person asked for is not said of
        /// their own place.
        struct Place: Encodable, Equatable {
            let kind: String
            let nm: Double?
            init(kind: String, nm: Double? = nil) {
                self.kind = kind
                self.nm = kind == "me" ? nil : nm
            }
        }

        /// What the rules need to go on from where the phone left off.
        struct Matched: Encodable, Equatable {
            var hex: String?
            var reg: String?
            var callsign: String?
            var origin: String?
            var destination: String?
            var originPos: [Double]?
            var destinationPos: [Double]?
            var routeUnconfirmed: Bool?
            var confirmed: Bool?
            var rejected: [String]?
            var state: String?
            var firstMatchedAt: Int?
            var lastSeenAt: Int?
            var landedAt: Int?
            var last: Heard?
            var airborneAt: Int?
            var awaySince: Int?
            var elsewhere: Bool?
            var over: Bool?
            var nearAt: Int?
            var visit: Int?
            var fired: [Fired]?
        }

        struct Heard: Encodable, Equatable {
            var lat: Double
            var lon: Double
            var altFt: Double?
            var ground: Bool
            var gs: Double?
            var track: Double?
            var vrate: Double?
            var callsign: String?
            var at: Int
            var antenna: Bool
        }

        struct Fired: Encodable, Equatable {
            var moment: String
            var at: Int
            var certain: Bool?
            var timeEstimated: Bool?
            var etaS: Int?
            var visit: Int?
        }
    }

    /// A list, signed by this phone and sealed to one radar. `box` is that
    /// radar's box key, checked first (LocationBox.verifiedBoxKey). Every
    /// call makes a new ephemeral key and nonce, so a retry is sealed again.
    static func seal(_ list: List, unit: String, to box: Curve25519.KeyAgreement.PublicKey,
                     signedBy identity: Curve25519.Signing.PrivateKey) throws -> String {
        guard list.watches.count <= listMostWatches else { throw Failure.tooMany }
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.sortedKeys, .withoutEscapingSlashes]
        guard let plain = paddedList(try encoder.encode(list)) else { throw Failure.tooLong }
        let phone = identity.publicKey.rawRepresentation.base64urlString
        let sig = try identity.signature(for: signedText(unit: unit, phone: phone, plain: plain))
        return try seal(sig + plain, to: box, salt: Data(), info: listInfo, about: phone + "\n" + unit)
    }

    /// The list's JSON padded to a whole number of blocks; nothing when it
    /// is longer than a list may be.
    static func paddedList(_ json: Data) -> Data? {
        let size = max(1, (json.count + listBlock - 1) / listBlock) * listBlock
        guard size <= listMax else { return nil }
        return json + Data(repeating: 0x20, count: size - json.count)
    }

    /// What is signed: the radar and the phone it is for and from, and the
    /// list as padded.
    static func signedText(unit: String, phone: String, plain: Data) -> Data {
        Data((listSigContext + unit + "\n" + phone + "\n").utf8) + plain
    }

    /// For the radar `unit` and this `phone` alone, with the key from the
    /// radar's pairing code, which the relay never sees (watchbox.pair_proof).
    static func proof(key: Data, unit: String, phone: String) -> String {
        Data(HMAC<SHA256>.authenticationCode(for: Data((proofContext + unit + "\n" + phone).utf8), using: SymmetricKey(data: key))).base64urlString
    }

    // ---- the alert, radar to phone ------------------------------------------

    enum Moment: String, Codable, CaseIterable { case tookOff = "took_off", heard, near, approach, landed, test }

    /// What a radar says it heard. Only `open` makes one; it is written down
    /// only in this phone's record of what it opened (WatchAlertInbox).
    /// Fields, never any wording: that is the app's own.
    struct Alert: Codable, Equatable {
        enum Kind: String, Codable { case flight, aircraft }
        enum Place: String, Codable { case radar, me }
        let v: Int
        /// Nothing for a test, as are `kind`, `name` and `hex`.
        let id: UUID?
        let kind: Kind?
        let moment: Moment
        /// When it happened, and when this copy was sealed.
        let at: Int
        let sent: Int
        let name: String?
        let hex: String?
        let origin: String?
        let destination: String?
        let certain: Bool?
        let timeEstimated: Bool?
        let over: Bool?
        let etaS: Int?
        let nm: Double?
        let place: Place?
        let home: Bool?
        let reg: String?
        let callsign: String?

        /// Whether it is something this phone can show and use. The radar
        /// keeps to the same rules before it seals one (watchbox.alert_plain).
        fileprivate var isSound: Bool {
            let times = 1...99_999_999_999
            guard v == 1, times.contains(at), times.contains(sent),
                  etaS.map({ (0...172_800).contains($0) }) ?? true,
                  nm.map({ (0...20_000).contains($0) && place == .radar }) ?? true,
                  [name, origin, destination, reg, callsign].allSatisfy({ $0.map(isPlain) ?? true }) else { return false }
            if moment == .test { return true }
            guard id != nil, name != nil, let kind, (moment == .near) == (kind == .aircraft),
                  moment != .near || place != nil,
                  let hex, isAddress(hex) else { return false }
            return true
        }
    }

    private static func isAddress(_ s: String) -> Bool {
        s.utf8.count == 6 && s.utf8.allSatisfy { (48...57).contains($0) || (97...102).contains($0) }
    }

    /// Short, and nothing in it but plain printed characters.
    private static func isPlain(_ s: String) -> Bool {
        (1...12).contains(s.utf8.count) && s.utf8.allSatisfy { (32...126).contains($0) }
    }

    /// This phone's key pair for alerts and the secret that goes with it,
    /// both told to the chosen radar alone, inside the sealed list.
    struct Keys {
        let priv: Curve25519.KeyAgreement.PrivateKey
        let auth: Data

        init?(priv: Data, auth: Data) {
            guard auth.count == authBytes, let priv = try? Curve25519.KeyAgreement.PrivateKey(rawRepresentation: priv) else { return nil }
            self.priv = priv; self.auth = auth
        }

        /// What the list says of them.
        var to: List.To { .init(pub: priv.publicKey.rawRepresentation.base64urlString, auth: auth.base64urlString) }
    }

    /// An alert from the radar `unit`, that came with the once-only key
    /// `key`; nothing when it is not one, or says something no radar would.
    /// Its age is a second question (`isCurrent`).
    static func open(_ blob: String, key: String, unit: String, with keys: Keys) -> Alert? {
        guard blob.utf8.count == alertChars,
              let plain = open(blob, with: keys.priv, salt: keys.auth, info: alertInfo, about: unit + "\n" + key),
              plain.count == alertSize, let alert = try? JSONDecoder().decode(Alert.self, from: plain), alert.isSound else { return nil }
        return alert
    }

    // ---- the flights and aircraft added at the radar's screen, radar to phone (#212) ------

    /// All of them, each time. Another field, from a later radar, is passed
    /// over.
    struct Shown: Decodable, Equatable {
        struct Flight: Decodable, Equatable {
            let id: UUID
            let number: String
            let callsign: String
            /// The day it leaves.
            let date: String
            let from: End
            let to: End
        }
        struct End: Decodable, Equatable {
            let code: String
            /// [lat, lon].
            let pos: [Double]
        }
        let v: Int
        /// When it was sealed, in milliseconds.
        let at: Int
        let flights: [Flight]
        /// The aircraft and types saved there. Nothing from an older radar,
        /// or while it can't tell which of them may be shown: that says
        /// nothing of them.
        let aircraft: [Aircraft]?

        struct Aircraft: Decodable, Equatable {
            let id: UUID
            /// An address, a tail number or both; or a type alone.
            let hex: String?
            let reg: String?
            let type: String?
            /// How near is near.
            let nm: Int
        }
        /// The radar doesn't accept this phone until it has scanned its code:
        /// the `at` of the list it refused.
        let scan: Int?

        /// The radar keeps to the same rules (watchbox.shown_plain).
        fileprivate var isSound: Bool {
            guard v == 1, (1...99_999_999_999_000).contains(at), flights.count <= shownMost,
                  Set(flights.map(\.id)).count == flights.count,
                  scan.map({ (1...99_999_999_999).contains($0) && flights.isEmpty && aircraft == nil }) ?? true else { return false }
            let planes = aircraft ?? []
            guard planes.count <= shownMost, Set(planes.map(\.id)).count == planes.count, planes.allSatisfy({ a in
                (1...50).contains(a.nm) && (a.type == nil) == (a.hex != nil || a.reg != nil)
                    && [a.reg, a.type].allSatisfy { $0.map(isPlain) ?? true } && a.hex.map(isAddress) ?? true
            }) else { return false }
            return flights.allSatisfy { f in
                [f.number, f.callsign, f.from.code, f.to.code].allSatisfy(isPlain) && isDay(f.date)
                    && [f.from.pos, f.to.pos].allSatisfy { $0.count == 2 && (-90...90).contains($0[0]) && (-180...180).contains($0[1]) }
            }
        }
    }

    /// Those flights and aircraft from the radar `unit`, sealed to this `phone`; nothing
    /// when any part of it is not what a radar sends.
    static func openShown(_ blob: String, unit: String, phone: String, with keys: Keys) -> Shown? {
        guard blob.utf8.count == shownChars,
              let plain = open(blob, with: keys.priv, salt: keys.auth, info: shownInfo, about: unit + "\n" + phone),
              plain.count == shownSize, let shown = try? JSONDecoder().decode(Shown.self, from: plain), shown.isSound else { return nil }
        return shown
    }

    /// "2026-01-10", and a day there is.
    private static func isDay(_ s: String) -> Bool {
        let b = [UInt8](s.utf8)
        guard b.count == 10, b[4] == 45, b[7] == 45, b.enumerated().allSatisfy({ $0 == 4 || $0 == 7 || (48...57).contains($1) }),
              let y = Int(s.prefix(4)), let m = Int(s.dropFirst(5).prefix(2)), let d = Int(s.suffix(2)) else { return false }
        return DateComponents(calendar: Calendar(identifier: .gregorian), year: y, month: m, day: d).isValidDate
    }

    // ---- its age ------------------------------------------------------------

    /// An alert that came as a push is refused when it was sealed longer ago
    /// than this; one collected when the app is opened, than `missedAgeS`.
    static let pushAgeS = 21_600
    static let missedAgeS = 86_400
    /// The radar's clock and the phone's may differ by this much.
    static let clockSlackS = 300

    /// Whether an alert is recent enough to be shown. The relay could keep
    /// one back or send it again; it cannot change when it was sealed.
    static func isCurrent(_ alert: Alert, now: Int, within ageS: Int = pushAgeS) -> Bool {
        alert.sent >= now - ageS && alert.sent <= now + clockSlackS
    }

    // ---- its words ----------------------------------------------------------

    /// What is shown when an alert cannot be opened. The relay's own words
    /// never are.
    static let fixedTitle = "StratoScan"
    static let fixedBody = "A flight or aircraft has news"

    /// A moment this recent when the alert is opened is told as happening.
    static let freshS = 300

    /// One line for an alert. It stays on the screen for hours, so it gives
    /// clock times and never counts down.
    /// A flight's says where it is going: the city `airports` has for the
    /// code (`city`), else the code.
    static func words(_ a: Alert, now: Int, locale: Locale = .current, timeZone: TimeZone = .current, airports: Data? = nil) -> String {
        func date(_ t: Int) -> Date { Date(timeIntervalSince1970: TimeInterval(t)) }
        func clock(_ t: Int) -> String {
            var style = Date.FormatStyle(date: .omitted, time: .shortened, locale: locale, timeZone: timeZone)
            style.calendar.timeZone = timeZone
            return date(t).formatted(style)
        }
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = timeZone
        // a moment that was not today has its date
        var day: String?
        if !calendar.isDate(date(a.at), inSameDayAs: date(now)) {
            var style = Date.FormatStyle(locale: locale, timeZone: timeZone).month(.abbreviated).day()
            style.calendar.timeZone = timeZone
            day = date(a.at).formatted(style)
        }
        let time = clock(a.at)
        let at = day.map { "on \($0) at \(time)" } ?? "at \(time)"
        let bare = day.map { "\($0), \(time)" } ?? time
        let fresh = now - a.at <= freshS
        var name = a.name ?? ""
        if a.kind == .flight, let to = a.destination {
            name += " to " + (airports.flatMap { city(of: to, in: $0) } ?? to)
        }
        switch a.moment {
        case .tookOff:
            return a.timeEstimated == true ? "\(name) has taken off, about \(bare) (estimated)" : "\(name) took off \(at)"
        case .heard:
            return fresh ? "\(name) picked up by your radar \(at)" : "\(name) was picked up by your radar \(at)"
        case .near:
            let place = a.place == .me ? "you" : "your radar"
            return fresh ? "\(name) is near \(place), \(bare)" : "\(name) was near \(place) \(at)"
        case .approach:
            // opened after it should be down, it is told as past
            guard fresh, a.etaS.map({ a.at + $0 >= now }) ?? true else { return "\(name) was on approach \(at)" }
            return "\(name) is on approach" + (a.etaS.map { ", landing about \(clock(a.at + $0)) (estimated)" } ?? "")
        case .landed:
            if a.certain != true { return "\(name) probably landed, about \(bare) (estimated)" }
            return a.timeEstimated == true ? "\(name) has landed, about \(bare) (estimated)" : "\(name) landed \(at)"
        case .test:
            return "Test alert from your radar, \(bare)"
        }
    }

    /// The city people know an airport by, from the app's own list
    /// (Airports, as AirportTable reads it): one line of it is read, not the
    /// whole, as the notification extension has little memory and time.
    static func city(of code: String, in airports: Data) -> String? {
        guard !code.isEmpty else { return nil }
        for line in String(decoding: airports, as: UTF8.self).split(separator: "\n") where !line.hasPrefix("#") {
            let f = line.split(separator: "\t", maxSplits: 10, omittingEmptySubsequences: false)
            guard f.count == 11, f[0] == code || f[1] == code else { continue }
            if !f[9].isEmpty { return String(f[9]) }
            let c = f[3].prefix { $0 != "(" && $0 != "," }.trimmingCharacters(in: .whitespaces)
            return c.isEmpty ? nil : c
        }
        return nil
    }

    // ---- the seal both share ------------------------------------------------

    /// `about` is what the seal is tied to. The ephemeral key and the nonce
    /// are given only by the test's vectors: never use either twice.
    static func seal(_ inner: Data, to recipient: Curve25519.KeyAgreement.PublicKey, salt: Data, info: Data, about: String,
                     ephemeral: Curve25519.KeyAgreement.PrivateKey = .init(), nonce: ChaChaPoly.Nonce = .init()) throws -> String {
        let eph = ephemeral.publicKey.rawRepresentation
        guard let key = key(ephemeral, recipient, salt: salt, info: info + eph + recipient.rawRepresentation) else { throw Failure.cannotSeal }
        let sealed = try ChaChaPoly.seal(inner, using: key, nonce: nonce, authenticating: Data(about.utf8))
        return (Data([format]) + eph + sealed.combined).base64urlString
    }

    private static func open(_ blob: String, with priv: Curve25519.KeyAgreement.PrivateKey, salt: Data, info: Data, about: String) -> Data? {
        // one blob has one spelling: only base64url's own characters, no padding
        guard let raw = Data(base64url: blob), raw.base64urlString == blob, raw.count > 1 + 32 + 12 + 16, raw.first == format else { return nil }
        let bytes = [UInt8](raw)
        let eph = Data(bytes[1..<33])
        guard let sender = try? Curve25519.KeyAgreement.PublicKey(rawRepresentation: eph),
              let key = key(priv, sender, salt: salt, info: info + eph + priv.publicKey.rawRepresentation),
              let box = try? ChaChaPoly.SealedBox(combined: Data(bytes[33...])) else { return nil }
        return try? ChaChaPoly.open(box, using: key, authenticating: Data(about.utf8))
    }

    /// Nothing for a public key that gives everybody the same secret.
    private static func key(_ priv: Curve25519.KeyAgreement.PrivateKey, _ pub: Curve25519.KeyAgreement.PublicKey,
                            salt: Data, info: Data) -> SymmetricKey? {
        guard let shared = try? priv.sharedSecretFromKeyAgreement(with: pub),
              shared.withUnsafeBytes({ $0.contains { $0 != 0 } }) else { return nil }
        return shared.hkdfDerivedSymmetricKey(using: SHA256.self, salt: salt, sharedInfo: info, outputByteCount: 32)
    }
}
