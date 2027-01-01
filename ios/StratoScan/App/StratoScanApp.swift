import SwiftUI
import WidgetKit

@main
struct StratoScanApp: App {
    @UIApplicationDelegateAdaptor(AppDelegate.self) private var appDelegate
    @StateObject private var pairing = PairingStore()
    @StateObject private var push = PushManager.shared
    @StateObject private var setup = RadarSetup()
    /// The owner's watches (#153), kept on this phone; WatchListReporter
    /// seals some of each for one radar, for its screen (#168) and for alerts
    /// with the app closed (#159).
    @StateObject private var watches = WatchList()

    init() {
        WatchSync.shared.start()   // tells the Watch app which radar to read
        // Start watching the network now, so the first look-up for the radar
        // knows whether the phone is on WiFi rather than guessing (2026-10-25).
        _ = Endpoint.shared
        // The public address is learned at home only from a radar paired here
        // (2026-10-26); the widget and the Watch don't learn it themselves.
        Endpoint.shared.pairedUnits = { PairingStore.savedUnits() }
        // The network's aircraft come from the relay, for every phone, paired
        // with a radar or not (2026-12-11, #127, #128), as routes do (#118;
        // RouteLookupClient). Set here, before the first look wants them.
        if RelayClient.isSet {
            NetworkFeed.relay = { at, nm, maxAge in await RelayClient().aircraft(around: at, nm: nm, maxAge: maxAge) }
        }
    }

    var body: some Scene {
        WindowGroup {
            ContentView()
                .preferredColorScheme(.dark)
                .environmentObject(pairing)
                .environmentObject(push)
                .environmentObject(watches)
                #if DEBUG
                // -seedWatches: placeholder watches, to check by hand that
                // they survive a restart and that a finished flight goes.
                .task { watches.seedIfAsked() }
                #endif
                // stratoscan://pair links (and older units' form of them): from the Camera app, the setup page,
                // or anything else that opens one.
                // stratoscan://setup links: a new radar's first-run code (2.18).
                .onOpenURL { url in
                    if !pairing.handle(url) { setup.handle(url, pairing: pairing) }
                }
                .environmentObject(setup)
                .fullScreenCover(isPresented: Binding(get: { setup.active }, set: { if !$0 { setup.cancel() } })) {
                    RadarSetupView(setup: setup)
                }
                // Push tokens can change; re-register whenever a radar is paired.
                // This also sends again any alert choice the relay never took.
                .task { if !pairing.radars.isEmpty { await push.enable() } }
                // A paired radar that has moved on the home network is found
                // again by Bonjour, not retyped (#76).
                .task { [pairing] in Endpoint.shared.finder = { await RadarFinder.find(pairing: pairing) } }
                // Flight alerts with the app closed (#159): what the person's
                // radar told of is taken in, then a list that is owed goes.
                // After iOS has said whether notifications are allowed.
                .onReceive(NotificationCenter.default.publisher(for: UIApplication.didBecomeActiveNotification)) { _ in
                    Task {
                        await PushManager.shared.refreshPermission()
                        await WatchListReporter.shared.cameForward()
                    }
                }
                .onReceive(NotificationCenter.default.publisher(for: UIApplication.didEnterBackgroundNotification)) { _ in
                    WatchListReporter.shared.wentToBackground()
                }
                .task {
                    while !Task.isCancelled {
                        try? await Task.sleep(for: .seconds(WatchListReporter.lookEveryS))
                        if UIApplication.shared.applicationState == .active { await WatchListReporter.shared.lookWhileOpen() }
                    }
                }
                .onReceive(watches.changed) { WatchListReporter.shared.listChanged($0) }
                // The widget refreshes on iOS's budget; opening the app is a good moment too.
                .onReceive(NotificationCenter.default.publisher(for: UIApplication.didBecomeActiveNotification)) { _ in
                    WidgetCenter.shared.reloadAllTimelines()
                    PushManager.shared.endFinishedActivities()
                    WatchSync.shared.push()
                    // Flights that are over are dropped from the watches.
                    pairing.forgetOldKeys()
                    watches.becameActive()
                    watches.showFlightsOnce(in: .standard)
                    // Where the phone is, sent again if it is old: the radar
                    // forgets a position after a week, and iOS only says
                    // when the phone moves (2026-12-20).
                    ApproachReporter.shared.refreshIfOld()
                    // At home: pick up a rename made on the radar (2.17).
                    Task { await pairing.refreshNames() }
                    // Notifications may have been switched in iOS Settings
                    // while the app was away, and a change the relay never
                    // took is tried again.
                    Task {
                        await PushManager.shared.becameActive()
                        // and its radars this phone's name, if they haven't it
                        await PushManager.shared.syncName(paired: !pairing.radars.isEmpty)
                    }
                }
        }
    }
}
