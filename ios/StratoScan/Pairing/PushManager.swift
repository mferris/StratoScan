import ActivityKit
import SwiftUI
import UIKit
import UserNotifications

/// Notifications from paired radars (roadmap 2.1). Apple gives this phone a
/// push token; the relay keeps it with the alert kinds chosen here, and
/// sends the radars' events to it. The token is only an address: the relay
/// never learns anything else about the phone.
@MainActor
final class PushManager: ObservableObject {
    static let shared = PushManager()

    /// The aircraft an alert was tapped for (#61): the radar opens on it.
    @Published var openHex: String?

    /// A watch alert was tapped (#159): the flight or aircraft it is about,
    /// or the list. Kept until the main screen can take it.
    enum WatchTap: Equatable { case watch(UUID), list }
    @Published var openWatch: WatchTap?

    enum Kind: String, CaseIterable, Identifiable {
        case emergency, notable, low_overhead, helicopter, approach, approach_me
        var id: String { rawValue }
        var title: String {
            switch self {
            case .emergency: return "Emergencies"
            case .notable: return "Notable aircraft"
            case .low_overhead: return "Low overhead"
            case .helicopter: return "Helicopters"
            case .approach: return "Approaching aircraft"
            case .approach_me: return "Approaching me"
            }
        }
        var detail: String {
            switch self {
            case .emergency: return "Squawk 7500, 7600 or 7700, at any distance"
            case .notable: return "Military, rare and listed aircraft within 30 nm"
            case .low_overhead: return "Anything within 2 miles below 5,000 ft"
            case .helicopter: return "Within about 3 miles"
            case .approach: return "A lock-screen countdown before one passes over your radar"
            case .approach_me: return "The same, for where you are. Needs location Always; your location is sent encrypted for your radar only"
            }
        }
    }

    /// Where the nearby alerts -- notable, low overhead, helicopter -- are
    /// about (#44): the radar, where the phone is, or both. Sent to the
    /// relay as the 'near_radar' / 'near_me' choices.
    enum Place: String, CaseIterable, Identifiable {
        case radar, me, both
        var id: String { rawValue }
        var title: String {
            switch self {
            case .radar: return "My radar"
            case .me: return "Where I am"
            case .both: return "Both"
            }
        }
    }

    /// When the approach countdown starts, for the radar and for the phone
    /// itself (#307): three minutes before, or within a distance. The raw
    /// value is the entry the relay takes in the list of kinds; none for the
    /// first, which is what every radar and relay does anyway.
    enum CountdownStart: String, CaseIterable, Identifiable {
        case time = "", mi5 = "approach_5mi", mi10 = "approach_10mi", mi20 = "approach_20mi"
        var id: String { rawValue }
        var title: String {
            switch self {
            case .time: return "3 minutes before"
            case .mi5: return "Within 5 miles"
            case .mi10: return "Within 10 miles"
            case .mi20: return "Within 20 miles"
            }
        }
    }

    @Published var countdownStart: CountdownStart {
        didSet {
            UserDefaults.standard.set(countdownStart.rawValue, forKey: Self.countdownStartKey)
            distanceUnknown = false      // asked again
            effectiveChanged()
        }
    }
    /// The relay is from before the distances: it has the other choices, and
    /// counts down by the time. Not kept: each opening of the app asks once
    /// more.
    @Published private(set) var distanceUnknown = false

    /// Either approach countdown is chosen, so when it starts matters.
    var choosesApproach: Bool { kinds.contains(.approach) || kinds.contains(.approach_me) }

    @Published var place: Place {
        didSet {
            UserDefaults.standard.set(place.rawValue, forKey: "stratoscan.alertPlace")
            effectiveChanged()
        }
    }

    /// The one switch over all of it (2026-11-17). Off, the relay is told to
    /// send this phone nothing, the lock-screen countdown included: iOS's
    /// own "Allow Notifications" doesn't stop a countdown, and with it off
    /// the app had no way to tell the relay anything. The choices below it
    /// are kept for when it goes back on.
    @Published var alertsOn: Bool {
        didSet {
            UserDefaults.standard.set(alertsOn, forKey: Self.alertsOnKey)
            effectiveChanged()
        }
    }

    /// What the relay is asked to send: nothing with the switch off or
    /// notifications refused in iOS, else the chosen kinds and where the
    /// nearby ones are about. Sorted, so the same choice always reads the same.
    var effectiveKinds: [String] {
        guard alertsOn, permission != .denied else { return [] }
        let where_: [String] = place == .radar ? ["near_radar"] : place == .me ? ["near_me"] : ["near_radar", "near_me"]
        let start = choosesApproach && countdownStart != .time ? [countdownStart.rawValue] : []
        return (kinds.map(\.rawValue) + where_ + start).sorted()
    }

    /// A kind that is kept but not sent for now: the radar's countdown while
    /// nearby alerts are about where the phone is alone. The relay drops it
    /// too (2026-12-20), so an older build's choice is honoured the same way.
    func paused(_ kind: Kind) -> Bool { kind == .approach && place == .me }

    /// What a kind's row says under the place chosen. With "Where I am" an
    /// emergency comes only while the phone is within the radar's reach
    /// (2026-12-20): the radar sends one to each phone near enough.
    func detail(_ kind: Kind) -> String {
        if paused(kind) { return "Not sent while nearby alerts are about where you are." }
        if kind == .emergency, place == .me { return "Squawk 7500, 7600 or 7700, while you're within about 100 nm of your radar" }
        // An iPad has no Dynamic Island to keep it in sight (#307).
        if kind == .approach, UIDevice.current.userInterfaceIdiom == .pad {
            return kind.detail + ". It stays in the app and on the Lock Screen"
        }
        return kind.detail
    }

    /// A lock-screen countdown may be started on this phone.
    private var wantsCountdown: Bool {
        let sent = effectiveKinds
        return (sent.contains(Kind.approach.rawValue) && !paused(.approach)) || sent.contains(Kind.approach_me.rawValue)
    }

    /// The phone's (encrypted) location is wanted by its radar: for
    /// "Approaching me", or nearby alerts about where it is. Never while
    /// nothing is sent to this phone.
    var needsLocation: Bool { !effectiveKinds.isEmpty && (kinds.contains(.approach_me) || place != .radar) }

    @Published private(set) var permission: UNAuthorizationStatus = .notDetermined
    @Published private(set) var registered = false
    /// The test button's result, and nothing else.
    @Published var message: String?
    /// The relay hasn't taken the current choices, and the last try failed.
    /// Stays until a try succeeds, whether or not Settings is open.
    @Published private(set) var syncFailed = false
    /// Why, when there is something worth saying.
    @Published private(set) var syncError: String?
    /// Apple gave no push token, and why.
    @Published private(set) var tokenProblem: String?
    @Published var kinds: Set<Kind> {
        didSet {
            UserDefaults.standard.set(kinds.map(\.rawValue), forKey: kindsKey)
            effectiveChanged()
        }
    }

    private let kindsKey = "radome.alertKinds"
    private static let countdownStartKey = "stratoscan.countdownStart"
    private static let alertsOnKey = "stratoscan.alertsOn"
    /// What the relay last accepted: the kinds, and whether they went with a
    /// push token. Kept across launches, so a change that never arrived is
    /// sent again the next time the app runs.
    private static let acceptedKey = "stratoscan.alertsAccepted"
    private var token: String?
    private var liveActivityToken: String?
    private var watchingActivities = false
    private let relay = RelayClient()

    /// Development builds (run from Xcode) get sandbox tokens; TestFlight and
    /// App Store builds get production ones. The relay must use the matching
    /// Apple server or the token is rejected.
    private var environment: String {
        #if DEBUG
        return "sandbox"
        #else
        return "production"
        #endif
    }

    private init() {
        let saved = UserDefaults.standard.stringArray(forKey: "radome.alertKinds")
        // Approaching aircraft is opt-in: near an airport it can be frequent.
        kinds = Set((saved ?? Kind.allCases.filter { $0 != .approach && $0 != .approach_me }.map(\.rawValue)).compactMap(Kind.init(rawValue:)))
        place = Place(rawValue: UserDefaults.standard.string(forKey: "stratoscan.alertPlace") ?? "") ?? .radar
        countdownStart = CountdownStart(rawValue: UserDefaults.standard.string(forKey: Self.countdownStartKey) ?? "") ?? .time
        alertsOn = UserDefaults.standard.object(forKey: Self.alertsOnKey) as? Bool ?? true
    }

    func refreshPermission() async {
        let now = await UNUserNotificationCenter.current().notificationSettings().authorizationStatus
        guard now != permission else { return }
        permission = now
        effectiveChanged()
    }

    /// The choices, or iOS's permission, changed what this phone should be
    /// sent: its location stops or starts with them, a countdown already on
    /// the lock screen comes down if none is wanted, and the relay is told.
    private func effectiveChanged() {
        let want = needsLocation
        if ApproachReporter.shared.enabled != want { ApproachReporter.shared.setEnabled(want) }
        if !wantsCountdown { endApproachActivities() }
        sync()
        // the watch list at the relay goes with the master switch (#159)
        WatchListReporter.shared.choicesChanged()
    }

    /// The app came to the front. Notifications may have been switched in
    /// iOS Settings meanwhile: off, the relay is told to send nothing; back
    /// on, Apple is asked for a token again.
    func becameActive() async {
        await refreshPermission()
        // a location the radars were to give back and the relay never heard
        ApproachReporter.shared.retryWithdrawal()
        guard !PairingStore.savedUnits().isEmpty else { return }
        if token == nil, allowed { askForToken() }
        distanceUnknown = false      // the relay may know it by now (#307)
        sync()
    }

    private var allowed: Bool { permission == .authorized || permission == .provisional || permission == .ephemeral }

    private func askForToken() {
        // the kinds wait a moment for the token, to go in one request with it
        if token == nil { awaitingToken = true }
        askedForToken = true
        UIApplication.shared.registerForRemoteNotifications()
    }

    /// Asks once (after the first pairing, when the reason is obvious), then
    /// registers with Apple. Safe to call repeatedly: tokens can change.
    func enable() async {
        let center = UNUserNotificationCenter.current()
        if (await center.notificationSettings()).authorizationStatus == .notDetermined {
            _ = try? await center.requestAuthorization(options: [.alert, .sound, .badge])
        }
        await refreshPermission()
        refused = nil      // a radar may just have been paired
        if allowed { askForToken() }
        // Without permission there is no token, and the choices go on their own.
        sync()
    }

    func didRegister(token data: Data) {
        token = data.map { String(format: "%02x", $0) }.joined()
        awaitingToken = false
        tokenProblem = nil
        resend()
    }

    func didFailToRegister(_ error: Error) {
        awaitingToken = false
        tokenProblem = "Could not register for notifications: \(error.localizedDescription)"
        sync()
    }

    /// This phone's name was changed in Settings: its radars are told.
    func nameChanged() { Task { await syncName(paired: true) } }

    /// The name the relay last took from this phone.
    private static let sentNameKey = "stratoscan.phoneNameSent"
    /// Tells the relay this phone's name when it hasn't the current one. With
    /// a token it goes with the registration; without one (notifications
    /// off) on its own, or such a phone stayed "iPhone" on its radar for
    /// good (review, 2026-11-15). Asked at each opening of the app, and sent
    /// only when the name is not the one last taken.
    func syncName(paired: Bool) async {
        guard paired else { return }
        let name = PhoneName.current
        guard UserDefaults.standard.string(forKey: Self.sentNameKey) != name else { return }
        if token != nil { resend(); return }
        if (try? await relay.setName(name)) != nil { UserDefaults.standard.set(name, forKey: Self.sentNameKey) }
    }

    // ---- telling the relay (2026-11-17) ----
    //
    // Every change goes through sync(). It used to be a task per flip of a
    // switch, in no order, so two quick flips could land the wrong way
    // round; a failure was shown once and never tried again; and with no
    // push token (notifications off in iOS) nothing was sent at all, so the
    // relay kept sending to a phone that had said no.

    private var sending = false
    private var changedWhileSending = false
    /// Counts what a registration carries besides the kinds (the tokens, the
    /// name), so one that changed during a send is not taken as sent.
    private var revision = 0
    private var awaitingToken = false
    /// Apple has been asked for a token since the app started.
    private var askedForToken = false
    /// Keeps the app running long enough to finish a send after it leaves
    /// the screen.
    private var sendTask = UIBackgroundTaskIdentifier.invalid
    /// The choices the relay turned away because this phone has no pairing
    /// there: nothing to try again until a radar is paired.
    private var refused: String?
    private var retry: Task<Void, Never>?
    private var failures = 0
    private static let retryDelays: [UInt64] = [5, 15, 60]

    private var accepted: String? {
        get { UserDefaults.standard.string(forKey: Self.acceptedKey) }
        set {
            // Settings shows whether the relay has the choices
            objectWillChange.send()
            UserDefaults.standard.set(newValue, forKey: Self.acceptedKey)
        }
    }

    /// The kinds, and whether they go with a push token. With notifications
    /// allowed they do, and that holds before Apple has handed this launch
    /// its token: what went with a token last time is not sent again, alone,
    /// just because the app started (a launch in the background for a
    /// location change never asks for one). A new token sends the
    /// registration again by itself (resend).
    private var desired: String { asked(effectiveKinds) }
    private func asked(_ kinds: [String]) -> String { kinds.joined(separator: ",") + (token != nil || allowed ? "|token" : "|kinds") }
    private func withoutDistance(_ kinds: [String]) -> [String] { kinds.filter { CountdownStart(rawValue: $0) == nil } }

    /// The relay doesn't have the current choices yet.
    var pending: Bool {
        guard RelayClient.isSet, !PairingStore.savedUnits().isEmpty else { return false }
        let want = desired
        // all but the distance, from a relay that doesn't know it (#307)
        if distanceUnknown, accepted == asked(withoutDistance(effectiveKinds)) { return false }
        return want != accepted && want != refused
    }

    /// The token or the name changed: the registration goes again whatever
    /// the kinds are.
    private func resend() {
        revision += 1
        accepted = nil
        sync()
    }

    /// Brings the relay in line with the choices. One request at a time: a
    /// change made during a send causes exactly one more, with the state as
    /// it then is, so the last word always wins.
    func sync() {
        if sending { changedWhileSending = true; return }
        sending = true
        // An "off" sent as the phone is locked or the app left must still
        // arrive: left alone, iOS suspends the app within a few seconds,
        // mid-request on a slow connection, and the relay goes on sending.
        // Asked, iOS gives about half a minute, as for a location report.
        if sendTask == .invalid {
            sendTask = UIApplication.shared.beginBackgroundTask(withName: "alert-choices") { [weak self] in
                self?.endSendTask()
            }
        }
        Task {
            repeat {
                changedWhileSending = false
                await attempt()
            } while changedWhileSending
            sending = false
            scheduleRetry()
            // Held through the first try again, and no longer.
            if retry == nil || failures > 1 { endSendTask() }
        }
    }

    private func endSendTask() {
        guard sendTask != .invalid else { return }
        UIApplication.shared.endBackgroundTask(sendTask)
        sendTask = .invalid
    }

    private func attempt() async {
        await refreshPermission()
        guard pending else { syncFailed = false; syncError = nil; return }
        // Notifications are allowed and Apple hasn't been asked for a token
        // since the app started: ask, and wait for it, whichever of the
        // app's openings got here first. Otherwise each launch sent the
        // kinds alone and then the registration, two requests for one.
        if token == nil, allowed, !askedForToken { askForToken() }
        if token == nil, awaitingToken { return }
        let sent = effectiveKinds, want = desired, at = revision
        do {
            var took = want
            do {
                try await tell(sent)
                distanceUnknown = false
            } catch let no as RelayClient.Failure where no.status == 400 && no.message == "unknown alert kind" && withoutDistance(sent) != sent {
                // An older relay refuses the whole list for the distance:
                // once more without it, so the other choices still arrive.
                let rest = withoutDistance(sent)
                took = asked(rest)
                try await tell(rest)
                // the choice may have gone back to the time meanwhile
                distanceUnknown = withoutDistance(effectiveKinds) != effectiveKinds
            }
            if at == revision { accepted = took }
            syncFailed = false
            syncError = nil
        } catch let no as RelayClient.Failure where no.status == 403 && no.message == "pair with a radar first" {
            // Expected before the first pairing, and nothing to try again.
            refused = want
            registered = false
            syncFailed = false
            syncError = nil
        } catch {
            if token != nil { registered = false }
            syncFailed = true
            // A relay from before this route answers 404; that says nothing
            // the owner can use.
            syncError = (error as? RelayClient.Failure)?.status == 404 ? nil : error.localizedDescription
        }
    }

    private func tell(_ sent: [String]) async throws {
        let name = PhoneName.current
        if let token {
            try await relay.register(token: token, environment: environment, kinds: sent,
                                     liveActivityToken: liveActivityToken, name: PhoneName.current)
            UserDefaults.standard.set(name, forKey: Self.sentNameKey)
            registered = true
        } else {
            // No token (notifications off in iOS): the kinds alone, so
            // "nothing" still reaches the relay.
            registered = try await relay.setKinds(sent)
        }
    }

    /// While the relay hasn't the choices, or still holds a location it was
    /// to give up, try again: after 5 s, 15 s, 60 s, then every minute.
    /// Nothing runs once it has the one and has dropped the other.
    private func scheduleRetry() {
        retry?.cancel()
        retry = nil
        guard pending || ApproachReporter.shared.withdrawalOwed else { failures = 0; return }
        let delay = Self.retryDelays[min(failures, Self.retryDelays.count - 1)]
        failures += 1
        retry = Task {
            try? await Task.sleep(nanoseconds: delay * 1_000_000_000)
            guard !Task.isCancelled else { return }
            awaitingToken = false      // Apple has had long enough
            ApproachReporter.shared.retryWithdrawal()
            sync()
        }
    }

    /// A withdrawal failed with the location still owed. The tries above
    /// are set going again if they had stopped; one already waiting, or a
    /// send whose end will look, is left alone, so the delays keep their
    /// order.
    func withdrawalStillOwed() {
        if retry == nil, !sending { scheduleRetry() }
    }

    /// Live Activities for approaching aircraft. Set up at every launch: the
    /// relay can start one while the app is not running, and iOS then wakes
    /// the app briefly so it can report that activity's token.
    func watchLiveActivities() {
        guard !watchingActivities else { return }
        watchingActivities = true
        // The token that lets the relay start an activity on this phone.
        Task {
            for await data in Activity<ApproachAttributes>.pushToStartTokenUpdates {
                liveActivityToken = data.map { String(format: "%02x", $0) }.joined()
                // it goes with the push token; without one yet, when that comes
                if token != nil { resend() } else { revision += 1 }
            }
        }
        // Each activity the relay starts: report its own token, used to end it.
        // Ones that already exist (started while the app was not running)
        // as well as new ones.
        for activity in Activity<ApproachAttributes>.activities { report(activity) }
        Task {
            for await activity in Activity<ApproachAttributes>.activityUpdates {
                report(activity)
                // A countdown the relay starts wakes the app where it lay,
                // and this loop is all that then runs. iOS tells nobody when
                // "Allow Notifications" is switched, so this is the first
                // chance to notice, with the app not opened since: the
                // countdown comes down if none is wanted, and the relay is
                // told, so this one is the last.
                await refreshPermission()
                if !wantsCountdown { endApproachActivities() }
                sync()
            }
        }
        endFinishedActivities()
    }

    /// The countdowns running now, for the card on the main screen (#307):
    /// iOS shows its own banner for a few seconds and no app can keep it up.
    @Published private(set) var countdowns: [ApproachCountdown] = []
    /// Those closed in the app. Their lock-screen cards stay.
    @Published private(set) var hiddenCountdowns: Set<String> = []

    func hideCountdown(_ id: String) { hiddenCountdowns.insert(id) }

    private func readCountdowns() {
        countdowns = Activity<ApproachAttributes>.activities.filter { $0.activityState == .active }
            .map { ApproachCountdown(id: $0.id, attributes: $0.attributes, state: $0.content.state) }
        hiddenCountdowns.formIntersection(countdowns.map(\.id))
    }

    private func report(_ activity: Activity<ApproachAttributes>) {
        readCountdowns()
        // ended by the relay, by iOS or on the lock screen: read again
        Task { for await _ in activity.activityStateUpdates { readCountdowns() } }
        Task {
            for await data in activity.pushTokenUpdates {
                let hex = data.map { String(format: "%02x", $0) }.joined()
                try? await relay.reportActivity(unit: activity.attributes.unit,
                                                hex: activity.attributes.hex, token: hex)
            }
        }
    }

    /// A backstop for the relay's end: any card whose pass is over by more
    /// than two minutes is taken down whenever the app runs.
    func endFinishedActivities() {
        // and what ended or began while the app was away is on its card, or off it
        readCountdowns()
        let cutoff = Date().addingTimeInterval(-120)
        for activity in Activity<ApproachAttributes>.activities where activity.content.state.eta < cutoff {
            Task {
                var done = activity.content.state
                done.passed = true
                await activity.end(ActivityContent(state: done, staleDate: nil), dismissalPolicy: .immediate)
            }
        }
    }

    /// No countdown is wanted any more: any on the lock screen comes down
    /// now, not when its aircraft has passed.
    private func endApproachActivities() {
        for activity in Activity<ApproachAttributes>.activities {
            Task { await activity.end(nil, dismissalPolicy: .immediate) }
        }
    }

    func sendTest() async {
        do {
            try await relay.testPush()
            message = "Sent. It should arrive in a few seconds."
        } catch {
            message = error.localizedDescription
        }
    }
}

/// One approach countdown, as the app's own card shows it (#307).
struct ApproachCountdown: Identifiable {
    let id: String
    let attributes: ApproachAttributes
    let state: ApproachAttributes.ContentState

    /// How long "Overhead" stays, in seconds.
    static let overheadS: TimeInterval = 5

    /// Those to show at `now`, the soonest first: not one closed here, nor
    /// one whose aircraft has passed.
    static func showing(_ all: [ApproachCountdown], hidden: Set<String>, at now: Date) -> [ApproachCountdown] {
        all.filter { !$0.state.passed && !hidden.contains($0.id) && now < $0.state.eta.addingTimeInterval(overheadS) }
            .sorted { ($0.state.etaUnix, $0.id) < ($1.state.etaUnix, $1.id) }
    }

    /// What the map says of a countdown's aircraft.
    enum Seen { case coming, turned, unseen }
    /// Turned away: farther off than it can fly in the time left (a third
    /// more for a bend, and 3 nm for how near a pass counts), and on a track
    /// that doesn't pass within 3 nm. Only late, or only in a turn, it is
    /// still coming. `bearing` is from the place it was to pass over.
    static func seen(bearing: Double, distanceNm: Double, track: Double?, speedKt: Double?, left: TimeInterval) -> Seen {
        guard let track, let speedKt, speedKt > 0, distanceNm > speedKt / 3600 * max(0, left) * 4 / 3 + 3 else { return .coming }
        let off = (track - bearing - 180) * .pi / 180            // 0: straight at it
        return cos(off) > 0 && abs(distanceNm * sin(off)) <= 3 ? .coming : .turned
    }

    /// The time left, for VoiceOver.
    static func spoken(_ seconds: TimeInterval) -> String {
        let s = Int(seconds.rounded(.up))
        guard s > 0 else { return "overhead now" }
        let parts = [(s / 60, "minute"), (s % 60, "second")].filter { $0.0 > 0 }
        return "overhead in " + parts.map { "\($0.0) \($0.1)\($0.0 == 1 ? "" : "s")" }.joined(separator: " ")
    }
}

/// Receives the push token from iOS, and lets alerts show while the app is open.
final class AppDelegate: NSObject, UIApplicationDelegate, UNUserNotificationCenterDelegate {
    func application(_ application: UIApplication,
                     didFinishLaunchingWithOptions launchOptions: [UIApplication.LaunchOptionsKey: Any]? = nil) -> Bool {
        UNUserNotificationCenter.current().delegate = self
        // iOS wants background tasks registered before this returns
        WatchListReporter.shared.begin()
        Task { @MainActor in
            PushManager.shared.watchLiveActivities()
            // Approaching me: iOS may have relaunched the app for a location
            // update. Not before iOS has said whether notifications are
            // allowed: refused, the phone's location isn't sent.
            await PushManager.shared.refreshPermission()
            ApproachReporter.shared.resumeIfEnabled()
            WatchListReporter.shared.woken()
        }
        return true
    }

    func application(_ application: UIApplication, didRegisterForRemoteNotificationsWithDeviceToken deviceToken: Data) {
        Task { @MainActor in PushManager.shared.didRegister(token: deviceToken) }
    }

    func application(_ application: UIApplication, didFailToRegisterForRemoteNotificationsWithError error: Error) {
        Task { @MainActor in PushManager.shared.didFailToRegister(error) }
    }

    func userNotificationCenter(_ center: UNUserNotificationCenter, willPresent notification: UNNotification) async
        -> UNNotificationPresentationOptions {
        let info = notification.request.content.userInfo["stratoscan"] as? [String: Any]
        // A watch alert that opened is told by the app's own banner (#159).
        if let info, WatchAlertPush.isOne(info), !WatchListReporter.shared.arrived(info) { return [] }
        return [.banner, .sound, .list]
    }

    /// Tapped: the app opens on the aircraft the alert is about (#61). The
    /// relay puts its hex in the payload (stratoscan.hex). A watch alert
    /// opens on its flight, whose id only this phone's extension puts there.
    func userNotificationCenter(_ center: UNUserNotificationCenter, didReceive response: UNNotificationResponse) async {
        let said = response.notification.request.content.userInfo["stratoscan"] as? [String: Any]
        if let said, WatchAlertPush.isOne(said) {
            let id = (said["watch"] as? String).flatMap(UUID.init(uuidString:))
            await MainActor.run { PushManager.shared.openWatch = id.map { .watch($0) } ?? .list }
            return
        }
        guard let info = said,
              let hex = info["hex"] as? String, !hex.isEmpty else { return }
        // tapped, it is no longer among the delivered ones LastHeard reads
        let one = LastHeard.Told(info, at: response.notification.date)
        await MainActor.run { if let one { LastHeard.shared.told([one]) } }
        await MainActor.run { PushManager.shared.openHex = hex.lowercased() }
    }
}
