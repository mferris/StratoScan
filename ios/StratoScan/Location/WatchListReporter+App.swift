import BackgroundTasks
import Combine
import CryptoKit
import Foundation
import Network
import UIKit
import UserNotifications

/// WatchListReporter as the app runs it (#159): its relay, keychain and
/// paired radars, and the moments iOS gives it to send what is owed.
extension WatchListReporter {
    static let shared = WatchListReporter(world: .app)

    /// Permitted in Info.plist (BGTaskSchedulerPermittedIdentifiers).
    static let refreshID = "stratoscan.watch-alerts"

    /// Once, before the app has finished launching. Nothing is read, asked or
    /// sent here.
    func begin() {
        WatchListReporterRuns.shared.begin(self)
    }

    /// The app has left the screen. Asks iOS for a moment later when
    /// something is still owed.
    func wentToBackground() {
        Task {
            await leftScreen()
            WatchListReporterRuns.shared.askForLater(self)
        }
    }
}

extension WatchListReporter.World {
    @MainActor static var app: Self {
        let relay = RelayClient()
        return .init(
            now: { WatchList.now() },
            identity: { try RelayIdentity.key() },
            paired: { PairingStore.savedUnitsIfKnown() },
            mayAlert: { PushManager.shared.alertsOn && PushManager.shared.permission != .denied },
            sharesLocation: { ApproachReporter.shared.enabled && !PairingStore.locationWithheld().contains($0) },
            vetted: { unit in
                guard let listed = try? await relay.units().map(\.unit) else { return nil }
                let mine = ApproachReporter.shared.vet(listed)
                return !listed.contains(unit) ? .gone : mine?.contains(unit) == true ? .yes : .stranger
            },
            boxKey: { await ApproachReporter.shared.boxKey(for: $0) },
            put: { list in
                do {
                    return .init(status: 200, rev: try await relay.watches(unit: list?.unit, blob: list?.blob))
                } catch let no as RelayClient.Failure {
                    return .init(status: no.status, reason: no.reason)
                } catch { return .init() }
            },
            held: { unit, ack, shown in
                do {
                    return try await relay.watchStatus(unit: unit, ack: ack, shown: shown)
                } catch let no as RelayClient.Failure {
                    return .init(status: no.status)
                } catch { return .init() }
            },
            watches: {
                let file = WatchFile(directory: WatchFile.defaultDirectory())
                var loaded = file.load()
                // A file set aside for making no sense leaves none behind it,
                // which is not a list the person emptied.
                let fm = FileManager.default
                if !fm.fileExists(atPath: file.url.path),
                   fm.fileExists(atPath: file.directory.appendingPathComponent(WatchFile.corruptName).path) { loaded.movedAside = true }
                return loaded
            },
            store: WatchAlertKeychain(),
            sleep: { try? await Task.sleep(for: .seconds($0)) },
            stayAwake: {
                // about half a minute from iOS to finish in, as for a location report
                var id = UIBackgroundTaskIdentifier.invalid
                let end: @MainActor () -> Void = {
                    guard id != .invalid else { return }
                    UIApplication.shared.endBackgroundTask(id)
                    id = .invalid
                }
                id = UIApplication.shared.beginBackgroundTask(withName: "watch-list") { MainActor.assumeIsolated { end() } }
                return end
            },
            delivered: {
                await UNUserNotificationCenter.current().deliveredNotifications().compactMap {
                    let info = $0.request.content.userInfo["stratoscan"] as? [String: Any]
                    // one that showed the fixed text has told of nothing
                    guard WatchAlertPush.isOne(info), info?["watch"] != nil else { return nil }
                    return info?["key"] as? String
                }
            },
            airports: { NSDataAsset(name: "Airports")?.data },
            mainRadar: { PairingStore.main(of: PairingStore.savedRadars()) },
            radarName: { unit in PairingStore.savedRadars().first { $0.unit == unit }?.name },
            pairKey: { PairKey.of($0) },
            unlisted: { await PairingStore.current?.refresh() })
    }
}

/// The network coming back, and iOS's background refresh.
@MainActor
private final class WatchListReporterRuns {
    static let shared = WatchListReporterRuns()
    private var bag: Set<AnyCancellable> = []
    private var network: NWPathMonitor?
    private var online = true

    func begin(_ reporter: WatchListReporter) {
        BGTaskScheduler.shared.register(forTaskWithIdentifier: WatchListReporter.refreshID, using: .main) { task in
            MainActor.assumeIsolated { self.run(task, reporter) }
        }
        // the network is watched only while this is on, or a list is to be taken back
        reporter.$saved.map { $0.on || $0.running || $0.withdrawal != nil }.removeDuplicates()
            .sink { [weak self, weak reporter] on in self?.watchNetwork(on, reporter) }.store(in: &bag)
    }

    private func watchNetwork(_ on: Bool, _ reporter: WatchListReporter?) {
        network?.cancel()
        network = nil
        guard on else { return }
        let monitor = NWPathMonitor()
        network = monitor
        online = true
        monitor.pathUpdateHandler = { [weak self, weak reporter] path in
            let now = path.status == .satisfied
            Task { @MainActor in
                guard let self else { return }
                let back = now && !self.online
                self.online = now
                if back, reporter?.owes == true { reporter?.woken() }
            }
        }
        monitor.start(queue: .global(qos: .utility))
    }

    func askForLater(_ reporter: WatchListReporter) {
        guard reporter.owes else { return }
        let request = BGAppRefreshTaskRequest(identifier: WatchListReporter.refreshID)
        request.earliestBeginDate = Date(timeIntervalSinceNow: 900)
        try? BGTaskScheduler.shared.submit(request)
    }

    private func run(_ task: BGTask, _ reporter: WatchListReporter) {
        // iOS is told once, whichever comes first
        var told = false
        let done: @MainActor (Bool) -> Void = { ok in
            guard !told else { return }
            told = true
            self.askForLater(reporter)
            task.setTaskCompleted(success: ok)
        }
        Task { @MainActor in
            // refused in iOS Settings meanwhile: the list is to be taken back
            await PushManager.shared.refreshPermission()
            reporter.woken()
            await reporter.worker?.value
            done(!reporter.owes)
        }
        task.expirationHandler = { Task { @MainActor in done(false) } }
    }
}
