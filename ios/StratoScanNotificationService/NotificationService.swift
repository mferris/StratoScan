import UserNotifications
import UIKit

/// Runs for each alert before it is shown (the relay marks them
/// mutable-content), and attaches the airline's logo when the aircraft is an
/// airline's (#60). The mark comes from the airline's own site, fetched by
/// AirlineLogos and kept in this extension's cache; nothing about the owner
/// is sent. Anything that fails leaves the alert as it came.
///
/// An alert for a watched flight or aircraft (#159) is the exception: it
/// comes sealed, is opened here, and nothing the relay wrote is ever shown.
final class NotificationService: UNNotificationServiceExtension {
    private let lock = NSLock()
    private var handler: ((UNNotificationContent) -> Void)?
    private var content: UNMutableNotificationContent?

    /// How long an alert may wait for its airline's mark (#86, 2026-10-26).
    /// The alert is held until this extension hands it back, and the two
    /// icon services, 8 s each, could hold an approaching aircraft's alert
    /// for half a minute. A mark not in hand by then is left off.
    static let logoWaitSeconds: Double = 4

    override func didReceive(_ request: UNNotificationRequest, withContentHandler contentHandler: @escaping (UNNotificationContent) -> Void) {
        lock.withLock { handler = contentHandler }
        let info = request.content.userInfo["stratoscan"] as? [String: Any]
        if let info, WatchAlertPush.isOne(info) { return watchAlert(info) }
        let c = (request.content.mutableCopy() as? UNMutableNotificationContent) ?? UNMutableNotificationContent()
        c.body = Self.unnamed(c.body, operator: info?["operator"] as? String, flight: info?["flight"] as? String)
        content = c
        guard let info, let airline = AirlineLogos.airline(forCallsign: info["flight"] as? String),
              let domain = airline.domain else { deliver(c); return }
        Task {
            let logo = await withTaskGroup(of: UIImage?.self) { g in
                g.addTask { await AirlineLogos.fetch(domain: domain) }
                g.addTask { try? await Task.sleep(for: .seconds(Self.logoWaitSeconds)); return nil }
                let first = await g.next() ?? nil
                g.cancelAll()
                return first
            }
            // its own copy: `c` may already be on its way, out of time
            let out = (c.mutableCopy() as? UNMutableNotificationContent) ?? c
            if let img = logo, let data = img.pngData() {
                // an attachment is moved into the notification's own store, so
                // it gets a copy of its own
                let url = FileManager.default.temporaryDirectory.appendingPathComponent("logo-\(domain)-\(UUID().uuidString).png")
                if (try? data.write(to: url)) != nil,
                   let att = try? UNNotificationAttachment(identifier: "airline", url: url, options: nil) {
                    out.attachments = [att]
                }
            }
            deliver(out)
        }
    }

    /// An alert's words without who a notable aircraft is listed under, which
    /// can be a person, in a public build (#125). The relay writes it as one
    /// part of the line and names it beside it; an airline's name stays.
    static func unnamed(_ body: String, operator op: String?, flight: String?) -> String {
        guard PublicBuild.isOn, let op, !op.isEmpty, AirlineLogos.airline(forCallsign: flight)?.name != op else { return body }
        return body.components(separatedBy: " · ").compactMap { part in
            if part == op { return nil }
            // the line's last part, with the callsign after it
            return part.hasPrefix(op + " (") ? String(part.dropFirst(op.count + 1)) : part
        }.joined(separator: " · ")
    }

    /// A sealed alert from the person's own radar. Built from nothing: the
    /// app's fixed text first, which is what shows if time runs out, then
    /// the real words when it opens. No logo is fetched, which would tell
    /// another site that this phone has news.
    private func watchAlert(_ info: [String: Any]) {
        func made(_ shown: WatchAlertPush.Shown) -> UNMutableNotificationContent {
            let c = UNMutableNotificationContent()
            c.title = shown.title
            c.body = shown.body
            c.threadIdentifier = WatchAlertPush.kind
            c.interruptionLevel = .active
            if !shown.silent { c.sound = .default }
            c.userInfo = ["stratoscan": shown.info]
            return c
        }
        content = made(.init())
        deliver(made(WatchAlertPush.shown(info, now: Int(Date().timeIntervalSince1970), inbox: WatchAlertInbox(),
                                          airports: Self.airports)))
    }

    /// The app's own list of airports, for the city a flight is going to.
    /// This extension lies inside the app (StratoScan.app/PlugIns), and may
    /// read it there. Not found: the alert says the airport's code.
    private static func airports() -> Data? {
        let app = Bundle.main.bundleURL.deletingLastPathComponent().deletingLastPathComponent()
        return Bundle(url: app).flatMap { NSDataAsset(name: "Airports", bundle: $0)?.data }
    }

    /// Out of time: show what there is.
    override func serviceExtensionTimeWillExpire() {
        if let content { deliver(content) }
    }

    /// Hands the alert back once only, whichever comes first.
    private func deliver(_ c: UNNotificationContent) {
        let h: ((UNNotificationContent) -> Void)? = lock.withLock {
            defer { handler = nil }
            return handler
        }
        h?(c)
    }
}
