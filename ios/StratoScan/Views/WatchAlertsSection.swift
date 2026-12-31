import SwiftUI
import UIKit

/// Settings: alerts for the person's flights and aircraft with the app
/// closed (#159), and which radar they and the flights shown on a radar
/// (#168) are for. Nothing at all shows until the relay says this phone may
/// use them; once on, it stays in sight until it has been turned off.
///
/// SettingsView asks the relay (`look`), not this view: it is empty until the
/// answer, and SwiftUI runs no task on a view with nothing in it.
struct WatchAlertsSection: View {
    @ObservedObject private var alerts = WatchListReporter.shared
    @EnvironmentObject private var pairing: PairingStore
    @EnvironmentObject private var push: PushManager
    /// The radar picked while it is off.
    @State private var picked: String?
    @State private var copied = false

    /// The one the map reads, when it is paired here; else the first.
    static func onTheMap(_ pairing: PairingStore) -> String? { PairingStore.main(of: pairing.radars) }
    /// None while the person is to pick one: it isn't picked for them.
    private var unit: String? { alerts.saved.unit ?? (alerts.saved.pick == true ? nil : picked ?? Self.onTheMap(pairing)) }

    /// Still being taken back from the relay.
    private var ending: Bool { !alerts.saved.on && alerts.saved.withdrawal != nil }

    var body: some View {
        if alerts.offered || alerts.saved.on || (alerts.saved.unit != nil && ending) || alerts.saved.lost == true { section }
    }

    private var section: some View {
        Section {
            Toggle(isOn: Binding(get: { alerts.saved.on }, set: turn)) {
                VStack(alignment: .leading, spacing: 2) {
                    Text(WatchAlertWords.title)
                    Text(WatchAlertWords.offered).font(.caption).foregroundColor(.secondary)
                }
            }
            .disabled(!alerts.saved.on && (unit == nil || !push.alertsOn || push.permission == .denied))
            .accessibilityHint(push.alertsOn ? "" : AlertsSection.offHint)
            if alerts.saved.lost == true {
                Text(WatchAlertWords.lost).font(.callout).foregroundColor(.orange)
                Button("OK") { alerts.lostRead() }
            }
            if alerts.picking {
                WatchRadarPick()
            } else if pairing.radars.count > 1 {
                Picker("Radar", selection: Binding(get: { unit ?? "" }, set: pick)) {
                    ForEach(pairing.radars) { Text($0.name).tag($0.unit) }
                }
            }
            if alerts.saved.running {
                if alerts.alerting {
                    TimelineView(.periodic(from: .now, by: 30)) { _ in test }
                    if alerts.testState != .waiting { Button(WatchAlertWords.test) { alerts.testAgain() } }
                }
                if alerts.notVetted { Text(WatchAlertWords.stranger).font(.callout).foregroundColor(.orange) }
                if let lasts = alerts.lasts { Text(lasts).font(.callout).foregroundColor(.secondary) }
            } else if ending {
                Text(WatchAlertWords.ending).font(.callout).foregroundColor(.secondary)
            }
            if let id = try? RelayIdentity.id() {
                VStack(alignment: .leading, spacing: 4) {
                    Text(WatchAlertWords.phoneID).font(.caption).foregroundColor(.secondary)
                    Text(id).font(.caption.monospaced()).textSelection(.enabled)
                    Button(copied ? "Copied" : "Copy") { UIPasteboard.general.string = id; copied = true }
                        .buttonStyle(.borderless)
                }
            }
        } footer: {
            Text(WatchAlertWords.who)
        }
    }

    @ViewBuilder private var test: some View {
        switch alerts.testState {
        case .none: EmptyView()
        case .waiting: Text(WatchAlertWords.testWaiting).font(.callout).foregroundColor(.secondary)
        case .worked: Label(WatchAlertWords.testWorked, systemImage: "checkmark.circle").font(.callout)
        case .failed:
            VStack(alignment: .leading, spacing: 2) {
                Text(WatchAlertWords.testFailed).font(.callout)
                Text(WatchAlertWords.testCauses).font(.caption).foregroundColor(.secondary)
            }
        }
    }

    private func turn(_ on: Bool) {
        alerts.turn(on: on, unit: unit)
        // iOS asks once whether StratoScan may notify, if it hasn't yet
        if on, push.permission == .notDetermined { Task { await push.enable() } }
    }

    private func pick(_ unit: String) {
        picked = unit
        if alerts.saved.on { alerts.turn(on: true, unit: unit) } else { alerts.choose(unit) }
    }
}

/// Once the main radar is unpaired with others still paired: that nothing
/// is shown, and the radars to choose from (#168). In Settings, over the
/// list and on a flight's page.
struct WatchRadarPick: View {
    @EnvironmentObject private var pairing: PairingStore

    var body: some View {
        Text(WatchAlertWords.pick).font(.callout).foregroundColor(.orange)
        Picker(WatchAlertWords.pickLabel, selection: Binding(get: { "" }, set: { WatchListReporter.shared.choose($0) })) {
            Text(WatchAlertWords.pickNone).tag("")
            ForEach(pairing.radars) { Text($0.name).tag($0.unit) }
        }
    }
}

/// Asked once for each main radar, before anything saved shows there. Never
/// over another question: `clear` is that this screen has none up.
struct ShowSavedQuestion: ViewModifier {
    let clear: Bool
    @ObservedObject private var alerts = WatchListReporter.shared
    @EnvironmentObject private var pairing: PairingStore
    @EnvironmentObject private var setup: RadarSetup
    @State private var up: WatchListReporter.Question?

    private var due: WatchListReporter.Question? {
        guard clear, !pairing.busy, pairing.pendingLink == nil, setup.pendingLink == nil, setup.unprotectedLink == nil, !setup.active else { return nil }
        return alerts.question
    }

    func body(content: Content) -> some View {
        content
            .task(id: due) {
                up = nil
                guard let due else { return }
                // after whatever was there has gone: one presentation at a time
                try? await Task.sleep(for: .seconds(0.6))
                if !Task.isCancelled { up = due }
            }
            .alert(WatchAlertWords.showQuestion(up?.name), isPresented: Binding(get: { up != nil }, set: { if !$0 { up = nil } }), presenting: up) { q in
                Button(WatchAlertWords.showYes) { alerts.answer(show: true, for: q.unit) }
                Button(WatchAlertWords.showNo) { alerts.answer(show: false, for: q.unit) }
            }
    }
}

/// On a flight's or an aircraft's page: whether the radar tells of it while
/// the app is closed, and how that stands. Only with those alerts on.
struct WatchClosedSection: View {
    @ObservedObject private var alerts = WatchListReporter.shared
    let watch: Watch
    let locked: Bool
    let turn: (Bool) -> Void

    var body: some View {
        if alerts.covering, watch.target.kind == .flight || watch.target.kind == .aircraft {
            Section {
                Toggle(WatchAlertWords.watchSwitch, isOn: Binding(get: { watch.alertsClosed != false }, set: turn))
                    .disabled(locked)
                if let line = alerts.line(watch) { Text(line).font(.footnote).foregroundColor(.secondary) }
            } footer: {
                Text(watch.target.kind == .flight ? WatchAlertWords.flightHeard : WatchAlertWords.heard)
            }
        }
    }
}

/// On a flight's or an aircraft's page: whether the radar's screen shows it (#168), and how
/// that stands. Only where it can.
struct WatchShownSection: View {
    @ObservedObject private var alerts = WatchListReporter.shared
    let watch: Watch
    let locked: Bool
    let turn: (Bool) -> Void

    var body: some View {
        if let radar = alerts.showsOn {
            Section {
                Toggle(WatchAlertWords.showSwitch(radar.name), isOn: Binding(get: { watch.showOnRadar }, set: turn))
                    .disabled(locked)
                if alerts.picking(for: [watch]) {
                    WatchRadarPick()
                } else if let line = alerts.showLine(watch) {
                    Text(line).font(.footnote).foregroundColor(.secondary)
                }
            } footer: {
                Text(WatchAlertWords.showNote)
            }
        }
    }
}

/// At the top of the list: what the radar told of that was never shown.
struct WatchAwaySection: View {
    @EnvironmentObject private var tracker: WatchTracker

    var body: some View {
        if !tracker.away.isEmpty {
            Section(WatchAlertWords.away) {
                ForEach(tracker.away.reversed()) { Text($0.text) }
                Button("OK") { tracker.dismissAway() }
            }
        }
    }
}
