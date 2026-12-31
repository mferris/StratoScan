import CryptoKit
import Foundation
import Security

/// This phone's identity with the StratoScan relay: an Ed25519 key made on the
/// phone and kept in its Keychain, never synced or backed up. Its public key
/// is the phone's id -- the same scheme units use (deploy/heartbeat.py,
/// relay/src/auth.js), so the relay verifies both the same way.
enum RelayIdentity {
    private static let service = "radome.relay.identity"
    private static let account = "phone-signing-key"

    enum Failure: LocalizedError {
        case keychain(OSStatus)
        var errorDescription: String? {
            if case .keychain(let s) = self { return "Could not use the Keychain (\(s))." }
            return nil
        }
    }

    static func key() throws -> Curve25519.Signing.PrivateKey {
        if let raw = try load() {
            return try Curve25519.Signing.PrivateKey(rawRepresentation: raw)
        }
        let key = Curve25519.Signing.PrivateKey()
        try store(key.rawRepresentation)
        return key
    }

    static func id() throws -> String {
        base64url(try key().publicKey.rawRepresentation)
    }

    /// The headers for one request. The signed message binds the time,
    /// method, path and body: `ts\nMETHOD\npath\nsha256hex(body)`.
    static func headers(method: String, path: String, body: Data, now: Date = Date(),
                        key given: Curve25519.Signing.PrivateKey? = nil) throws -> [String: String] {
        let key = try given ?? key()
        let ts = String(Int(now.timeIntervalSince1970))
        let hash = SHA256.hash(data: body).map { String(format: "%02x", $0) }.joined()
        let message = "\(ts)\n\(method.uppercased())\n\(path)\n\(hash)"
        let sig = try key.signature(for: Data(message.utf8))
        return ["X-FR-Phone": base64url(key.publicKey.rawRepresentation),
                "X-FR-Time": ts,
                "X-FR-Sig": base64url(sig)]
    }

    static func base64url(_ data: Data) -> String {
        data.base64EncodedString()
            .replacingOccurrences(of: "+", with: "-")
            .replacingOccurrences(of: "/", with: "_")
            .replacingOccurrences(of: "=", with: "")
    }

    private static func load() throws -> Data? {
        let query: [String: Any] = [kSecClass as String: kSecClassGenericPassword,
                                    kSecAttrService as String: service,
                                    kSecAttrAccount as String: account,
                                    kSecReturnData as String: true]
        var out: CFTypeRef?
        let status = SecItemCopyMatching(query as CFDictionary, &out)
        if status == errSecItemNotFound { return nil }
        guard status == errSecSuccess else { throw Failure.keychain(status) }
        return out as? Data
    }

    private static func store(_ raw: Data) throws {
        let item: [String: Any] = [kSecClass as String: kSecClassGenericPassword,
                                   kSecAttrService as String: service,
                                   kSecAttrAccount as String: account,
                                   kSecAttrAccessible as String: kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly,
                                   kSecValueData as String: raw]
        let status = SecItemAdd(item as CFDictionary, nil)
        guard status == errSecSuccess else { throw Failure.keychain(status) }
    }
}

/// The key each paired radar's own code held (`k` in the link), by which this
/// phone proves to that radar that it read the code, inside its sealed list. In
/// this phone's Keychain only, never synced or backed up, and never sent to
/// the relay in any form.
enum PairKey {
    private static let service = "stratoscan.pair.key"

    /// 16 bytes, spelled the one way; nothing for anything else.
    static func read(_ text: String) -> Data? {
        guard text.utf8.count == 22, let raw = Data(base64url: text), raw.count == 16, raw.base64urlString == text else { return nil }
        return raw
    }

    private static func query(_ unit: String) -> [String: Any] {
        [kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: service, kSecAttrAccount as String: unit]
    }

    static func of(_ unit: String) -> Data? {
        var out: CFTypeRef?
        let q = query(unit).merging([kSecReturnData as String: true]) { a, _ in a }
        return SecItemCopyMatching(q as CFDictionary, &out) == errSecSuccess ? out as? Data : nil
    }

    /// All of them: with no radar paired they are an earlier installation's,
    /// as iOS keeps the keychain when an app is deleted.
    static func forgetAll() {
        SecItemDelete([kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: service] as CFDictionary)
    }

    /// The last code's takes the place of any before it; nothing forgets it.
    static func keep(_ key: Data?, for unit: String) {
        SecItemDelete(query(unit) as CFDictionary)
        guard let key else { return }
        SecItemAdd(query(unit).merging([kSecAttrAccessible as String: kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly,
                                        kSecValueData as String: key]) { a, _ in a } as CFDictionary, nil)
    }
}
