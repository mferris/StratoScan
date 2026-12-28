import CryptoKit
import Foundation
import Security

/// What the app and its notification extension share for watch alerts
/// (#159): this phone's alert keys, and a record of the alerts already
/// opened. Both are in a keychain group of their own, which holds nothing
/// else: the phone's identity with the relay (RelayIdentity) stays in the
/// app's own group, where the extension can't read it.
///
/// Nothing here asks a network, reads a clock or logs anything.

/// The keychain, as far as this file needs it. A test has one in memory.
protocol WatchAlertStore {
    func read(_ service: String, _ account: String) -> WatchAlertStored
    /// Adds an item that must not be there yet.
    func add(_ service: String, _ account: String, _ data: Data) -> WatchAlertAdded
    /// Adds it, or puts it in place of the one there.
    func set(_ service: String, _ account: String, _ data: Data) -> Bool
    /// True when it is gone, or was never there.
    func remove(_ service: String, _ account: String) -> Bool
    /// Every item of a service; nothing when they can't be read now.
    func all(_ service: String) -> [String: Data]?
}

enum WatchAlertStored: Equatable {
    case item(Data)
    /// The keychain said exactly "item not found".
    case none
    /// Any other answer: not unlocked since a restart, or no right to the
    /// group. It says nothing about what is there, so nothing is changed.
    case unavailable
}
enum WatchAlertAdded { case added, exists, unavailable }

/// The shared keychain group. Its full name begins with the developer's team
/// prefix, so each target's Info.plist has it, filled in when it is built.
struct WatchAlertKeychain: WatchAlertStore {
    static let infoKey = "StratoScanWatchAlertGroup"
    let group: String

    init(group: String = Bundle.main.object(forInfoDictionaryKey: Self.infoKey) as? String ?? "") { self.group = group }

    private func query(_ service: String, _ account: String? = nil) -> [String: Any] {
        var q: [String: Any] = [kSecClass as String: kSecClassGenericPassword,
                                kSecAttrAccessGroup as String: group,
                                kSecAttrService as String: service]
        if let account { q[kSecAttrAccount as String] = account }
        return q
    }

    func read(_ service: String, _ account: String) -> WatchAlertStored {
        guard !group.isEmpty else { return .unavailable }
        var q = query(service, account)
        q[kSecReturnData as String] = true
        var out: CFTypeRef?
        switch SecItemCopyMatching(q as CFDictionary, &out) {
        case errSecSuccess: return (out as? Data).map { .item($0) } ?? .unavailable
        case errSecItemNotFound: return .none
        default: return .unavailable
        }
    }

    func add(_ service: String, _ account: String, _ data: Data) -> WatchAlertAdded {
        guard !group.isEmpty else { return .unavailable }
        var q = query(service, account)
        q[kSecValueData as String] = data
        // Readable while the phone is locked, which the extension needs, but
        // not before the first unlock; never in a backup or on another phone.
        q[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
        switch SecItemAdd(q as CFDictionary, nil) {
        case errSecSuccess: return .added
        case errSecDuplicateItem: return .exists
        default: return .unavailable
        }
    }

    func set(_ service: String, _ account: String, _ data: Data) -> Bool {
        guard !group.isEmpty else { return false }
        switch SecItemUpdate(query(service, account) as CFDictionary, [kSecValueData as String: data] as CFDictionary) {
        case errSecSuccess: return true
        case errSecItemNotFound: return add(service, account, data) == .added
        default: return false
        }
    }

    func remove(_ service: String, _ account: String) -> Bool {
        guard !group.isEmpty else { return false }
        let status = SecItemDelete(query(service, account) as CFDictionary)
        return status == errSecSuccess || status == errSecItemNotFound
    }

    func all(_ service: String) -> [String: Data]? {
        guard !group.isEmpty else { return nil }
        var q = query(service)
        q[kSecMatchLimit as String] = kSecMatchLimitAll
        q[kSecReturnAttributes as String] = true
        q[kSecReturnData as String] = true
        var out: CFTypeRef?
        let status = SecItemCopyMatching(q as CFDictionary, &out)
        if status == errSecItemNotFound { return [:] }
        guard status == errSecSuccess, let items = out as? [[String: Any]] else { return nil }
        var found: [String: Data] = [:]
        for item in items {
            if let account = item[kSecAttrAccount as String] as? String, let data = item[kSecValueData as String] as? Data {
                found[account] = data
            }
        }
        return found
    }
}

/// This phone's alert keys: the pair the chosen radar seals to now, and for
/// a day the one before it, for alerts already on their way.
struct WatchAlertKeys {
    static let service = "stratoscan.watch-alert"
    static let previousKeepS = 86_400

    struct Kept: Codable, Equatable {
        var v = 1
        /// The radar it was given to. An alert from another does not open.
        var unit: String
        var priv: Data
        var auth: Data
        var made: Int
        /// When the pair after it was made, or the switch went off.
        var retired: Int?
        var pair: WatchAlertBox.Keys? { .init(priv: priv, auth: auth) }
    }
    enum Found: Equatable { case kept(Kept), none, unavailable }

    let store: WatchAlertStore

    func current() -> Found { read("current") }

    private func read(_ account: String) -> Found {
        switch store.read(Self.service, account) {
        case .none: return .none
        case .unavailable: return .unavailable
        case .item(let data):
            // an item that makes no sense is no key at all
            guard let kept = try? JSONDecoder().decode(Kept.self, from: data), kept.pair != nil else { return .none }
            return .kept(kept)
        }
    }

    private func write(_ kept: Kept, _ account: String) -> Bool {
        guard let data = try? JSONEncoder().encode(kept) else { return false }
        return store.set(Self.service, account, data)
    }

    /// A new pair for this radar. False, and nothing changed, when the
    /// keychain can't be used now.
    func rotate(unit: String, now: Int) -> Bool {
        guard current() != .unavailable, retire(now: now) else { return false }
        let auth = SymmetricKey(size: .bits256).withUnsafeBytes { Data($0) }
        return write(Kept(unit: unit, priv: Curve25519.KeyAgreement.PrivateKey().rawRepresentation, auth: auth, made: now), "current")
    }

    /// The pair in use becomes the one before, and nothing takes its place.
    func retire(now: Int) -> Bool {
        switch current() {
        case .unavailable: return false
        case .none: return true
        case .kept(var kept):
            kept.retired = now
            return write(kept, "previous") && store.remove(Self.service, "current")
        }
    }

    func removeAll() -> Bool {
        let gone = ["current", "previous"].map { store.remove(Self.service, $0) }
        return !gone.contains(false)
    }

    /// The pairs an alert may still be sealed to, newest first; nothing when
    /// the keychain can't be read.
    func forOpening(now: Int) -> [Kept]? {
        var out: [Kept] = []
        switch current() {
        case .unavailable: return nil
        case .none: break
        case .kept(let kept): out.append(kept)
        }
        switch read("previous") {
        case .unavailable: return nil
        case .none: break
        case .kept(let kept):
            if let retired = kept.retired, now - retired <= Self.previousKeepS { out.append(kept) }
        }
        return out
    }

    /// The day is over: the pair before goes.
    func forgetOld(now: Int) {
        if case .kept(let kept) = read("previous"), now - (kept.retired ?? 0) > Self.previousKeepS {
            _ = store.remove(Self.service, "previous")
        }
    }
}

/// The alerts this phone has opened, one keychain item each, so that the app
/// and the extension never write the same one. An item says an alert was
/// told, so it is not told again, and keeps what it said for the app to
/// bring its own list up to date.
struct WatchAlertInbox {
    static let service = "stratoscan.watch-opened"
    /// An item goes once the app has used it and it is about a day old. The
    /// ten minutes more are for clocks that differ: by then the alert itself
    /// is too old to be opened again (WatchAlertBox.missedAgeS).
    static let usedKeepS = 87_000
    static let keepS = 604_800
    static let most = 100
    /// The radar sends an alert again when Apple's answer was lost, and the
    /// copy takes the first one's place on the screen. This soon after, it
    /// says the same as the first.
    static let sameAgainS = 600

    struct Record: Codable, Equatable {
        var v = 1
        var key: String
        var openedAt: Int
        var alert: WatchAlertBox.Alert
        /// The phone's own list has been brought up to date from it.
        var applied = false
        /// The relay has been told, and has deleted its copy.
        var acked = false
        /// Shown under "While you were away", and not read there yet.
        var listed = false
    }

    enum Result: Equatable {
        case opened(WatchAlertBox.Alert)
        /// Opened before.
        case again(Record)
        /// Not for this phone, not from its radar, changed, or too old.
        case refused
        /// The keys can't be read now: it may well be good.
        case unavailable
    }

    let store: WatchAlertStore
    private var keys: WatchAlertKeys { .init(store: store) }

    init(store: WatchAlertStore = WatchAlertKeychain()) { self.store = store }

    /// Opens an alert and records it. `within` is how old a copy may be.
    func receive(blob: String, key: String, now: Int, within ageS: Int = WatchAlertBox.pushAgeS, listed: Bool = false) -> Result {
        guard let pairs = keys.forOpening(now: now) else { return .unavailable }
        for kept in pairs {
            guard let pair = kept.pair, let alert = WatchAlertBox.open(blob, key: key, unit: kept.unit, with: pair) else { continue }
            guard WatchAlertBox.isCurrent(alert, now: now, within: ageS) else { return .refused }
            let record = Record(key: key, openedAt: now, alert: alert, listed: listed && alert.moment != .test)
            guard let data = try? JSONEncoder().encode(record) else { return .refused }
            if store.add(Self.service, key, data) == .exists, let first = self.record(key) { return .again(first) }
            return .opened(alert)
        }
        return .refused
    }

    func record(_ key: String) -> Record? {
        guard case .item(let data) = store.read(Self.service, key) else { return nil }
        return try? JSONDecoder().decode(Record.self, from: data)
    }

    /// Every one kept, oldest first; nothing when they can't be read now.
    func records() -> [Record]? {
        store.all(Self.service).map { items in
            items.values.compactMap { try? JSONDecoder().decode(Record.self, from: $0) }
                .sorted { ($0.alert.at, $0.key) < ($1.alert.at, $1.key) }
        }
    }

    func change(_ key: String, _ how: (inout Record) -> Void) {
        guard var record = record(key) else { return }
        let was = record
        how(&record)
        guard record != was, let data = try? JSONEncoder().encode(record) else { return }
        _ = store.set(Self.service, key, data)
    }

    /// What is past its time goes, and what is over the hundred newest.
    func prune(now: Int) {
        guard let items = store.all(Self.service) else { return }
        var kept: [(key: String, at: Int)] = []
        for (account, data) in items {
            guard let r = try? JSONDecoder().decode(Record.self, from: data), now - r.openedAt < Self.keepS,
                  !(r.applied && now - r.openedAt > Self.usedKeepS) else {
                _ = store.remove(Self.service, account)
                continue
            }
            kept.append((account, r.openedAt))
        }
        for old in kept.sorted(by: { $0.at > $1.at }).dropFirst(Self.most) { _ = store.remove(Self.service, old.key) }
    }

    func removeAll() -> Bool {
        guard let items = store.all(Self.service) else { return false }
        return !items.keys.map { store.remove(Self.service, $0) }.contains(false)
    }
}

/// What a watch alert's push is shown as. The relay's own words, and
/// anything else it put in the push, are never used.
enum WatchAlertPush {
    static let kind = "watch"

    struct Shown: Equatable {
        var title = WatchAlertBox.fixedTitle
        var body = WatchAlertBox.fixedBody
        var silent = false
        var key: String?
        /// The watch it is about, and the moment, when it opened.
        var watch: String?
        var moment: String?
        var at: Int?

        /// What a tap on it, and the app when it is open, are told.
        var info: [String: Any] {
            var out: [String: Any] = ["kind": WatchAlertPush.kind]
            if let key { out["key"] = key }
            if let watch { out["watch"] = watch }
            if let moment { out["moment"] = moment }
            if let at { out["at"] = at }
            return out
        }
    }

    static func isOne(_ info: [String: Any]?) -> Bool { info?["kind"] as? String == kind }

    static func shown(_ info: [String: Any], now: Int, inbox: WatchAlertInbox,
                      locale: Locale = .current, timeZone: TimeZone = .current, airports: () -> Data? = { nil }) -> Shown {
        guard let key = info["key"] as? String, let blob = info["blob"] as? String else { return Shown() }
        var out = Shown(key: key)
        let alert: WatchAlertBox.Alert
        switch inbox.receive(blob: blob, key: key, now: now) {
        case .opened(let new):
            inbox.prune(now: now)
            alert = new
        case .again(let first):
            // told already: no second sound, and after a while no words
            out.silent = true
            guard now - first.openedAt <= WatchAlertInbox.sameAgainS else { return out }
            alert = first.alert
        case .refused, .unavailable:
            return out
        }
        out.body = WatchAlertBox.words(alert, now: now, locale: locale, timeZone: timeZone,
                                       airports: alert.destination == nil ? nil : airports())
        out.watch = alert.id?.uuidString
        out.moment = alert.moment.rawValue
        out.at = alert.at
        return out
    }
}
