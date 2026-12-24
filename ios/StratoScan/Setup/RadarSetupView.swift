import SwiftUI

/// The screens for setting up a new radar from the app (roadmap 2.18). The
/// work is in RadarSetup; this only shows where it has got to and asks for
/// the things the phone can't know or mustn't decide: a name, whether the
/// radar's location is taken from this phone, and the home WiFi password.
struct RadarSetupView: View {
    @ObservedObject var setup: RadarSetup
    @FocusState private var pskFocused: Bool
    /// The Done step's "Choose a password" (#142, 2026-12-13).
    @State private var choosingPassword = false
    @State private var newPassword = ""
    @State private var againPassword = ""

    var body: some View {
        NavigationStack {
            Group {
                switch setup.step {
                case .use: useStep
                case .health: healthStep
                case .name: nameStep
                case .wifi: wifiStep
                case .done: doneStep
                case .failed(let why): failedStep(why)
                default: working
                }
            }
            .navigationTitle("Set up a radar")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                if setup.step != .done {
                    ToolbarItem(placement: .cancellationAction) {
                        Button("Cancel") { setup.cancel() }
                    }
                }
            }
        }
        .interactiveDismissDisabled()
    }

    private var working: some View {
        VStack(spacing: 18) {
            StratoScanLogo(height: 40)
            ProgressView().controlSize(.large)
            Text(setup.detail).multilineTextAlignment(.center).foregroundStyle(.secondary)
            Text(stepCaption).font(.caption).foregroundStyle(.tertiary)
            // After a minute with no radar online (#112, 2026-12-05): look on
            // its setup network for why, instead of waiting out the clock.
            // Since #140 (2026-12-13) the wait also looks by itself from 90 s;
            // Retry looks now.
            if setup.step == .pairing && setup.stillWaiting {
                Button(setup.retrying ? "Checking…" : "Retry") { Task { await setup.retryFromRadar() } }
                    .buttonStyle(.bordered)
                    .disabled(setup.retrying)
            }
        }
        .padding(32)
    }

    private var stepCaption: String {
        switch setup.step {
        case .joining: return "Step 1 of 5"
        case .use, .health, .claiming, .details: return "Step 2 of 5"
        case .switching, .pairing: return "Step 4 of 5"
        case .finding: return "Step 5 of 5"
        default: return ""
        }
    }

    /// The words about what goes out, as on the radar's screen and its
    /// setup page (#136).
    static let healthConsent = "A short check every few hours to the maintainer, never your location, network or what flew overhead. While on, the radar also gets the network\u{2019}s aircraft (from FlyItalyADSB), routes and owners through StratoScan\u{2019}s service, which is told only places rounded to about 30 miles and keeps nothing about who asked."
    static let healthGivenLine = "On from setup, because this radar was built to be given. Reports go to the StratoScan maintainer. Switch them off here; the radar won\u{2019}t turn them back on unless it is erased."

    /// What the radar is for (#242), asked before the claim it goes with.
    private var useStep: some View {
        Form {
            Section {
                ForEach(Use.allCases, id: \.self) { u in
                    Button(u.title) { setup.answerUse(u) }
                }
            } header: {
                // a question, not a heading in capitals
                Text(Use.radarQuestion).font(.headline).foregroundStyle(.primary).textCase(nil)
            }
            Section {
                Button("Skip") { setup.answerUse(nil) }
            }
        }
    }

    /// Health reports, asked before the radar is claimed (#136, 2026-12-12),
    /// with on pre-selected: the answer goes with the claim.
    private var healthStep: some View {
        Form {
            Section {
                Toggle("Send health reports", isOn: $setup.sendHealthReports)
            } header: {
                Text("Health reports")
            } footer: {
                Text(Self.healthConsent + (setup.healthGiven ? "\n\n" + Self.healthGivenLine : "")
                     + "\n\nChange it later on the radar's screen or its setup page.")
            }
            Section {
                Button { setup.answerHealth() } label: { Text("Continue").bold() }
            } footer: {
                if let p = setup.healthProblem { Text(p).foregroundStyle(Color.orange) }
            }
        }
    }

    private var nameStep: some View {
        Form {
            Section {
                TextField("Name", text: $setup.name)
                    .textInputAutocapitalization(.words)
                    .submitLabel(.done)
            } header: {
                Text("Name this radar")
            } footer: {
                Text("Shown on its screen and paired phones, not its public page. Change it later on the radar.")
            }
            // The health answer couldn't be saved with the claim (#136).
            if let p = setup.healthProblem {
                Section { Text(p).foregroundStyle(Color.orange) }
            }
            // Where the radar is (#109, 2026-12-04): this phone's position is
            // the first, suggested choice, as the radar is usually right beside
            // the phone at setup. Still nothing until the owner taps it
            // (SR-06, 2026-11-15): iOS is asked, and the position sent, only
            // from that button. The app has no address search of its own, so
            // the other choice leaves the location to the radar's screen,
            // which has one.
            Section {
                if let result = setup.phoneResult {
                    Label(result, systemImage: "location.fill")
                    Button {
                        Task { await setup.saveName() }
                    } label: {
                        HStack { Text("Continue").bold(); if setup.busy { Spacer(); ProgressView() } }
                    }
                    .disabled(setup.busy || setup.airportQuestion != nil)
                    Button("Use this phone's location again") { setup.useThisPhone() }
                        .disabled(setup.busy || setup.airportQuestion != nil)
                } else {
                    Button { setup.useThisPhone() } label: {
                        HStack(spacing: 12) {
                            Image(systemName: "location.fill").font(.title3)
                            VStack(alignment: .leading, spacing: 2) {
                                Text("Use this phone's location").font(.headline)
                                Text("Stand next to the radar").font(.subheadline).opacity(0.85)
                            }
                            Spacer()
                            if setup.busy { ProgressView().tint(.white) }
                        }
                        .padding(.vertical, 6)
                        .frame(maxWidth: .infinity, alignment: .leading)
                    }
                    .buttonStyle(.borderedProminent)
                    .listRowInsets(EdgeInsets(top: 8, leading: 12, bottom: 8, trailing: 12))
                    .disabled(setup.busy || setup.airportQuestion != nil)
                    Button("Set it later on the radar's screen") { setup.setLocationLater() }
                        .disabled(setup.busy || setup.airportQuestion != nil)
                }
            } header: {
                Text("Where the radar is")
            } footer: {
                // while iOS asks about location and a position comes (2026-11-15)
                Text(setup.busy && !setup.detail.isEmpty
                     ? setup.detail
                     : setup.locationProblem ?? (setup.phoneResult != nil
                        ? "Next, the home airport is checked against it. Change it later on the radar's screen."
                        : "Only when you tap it, this phone's exact position is sent once to the radar, over this network, as its location. Or set it later on the radar's screen. Time zone and region came from this phone."))
                    .foregroundStyle(setup.locationProblem != nil && !setup.busy ? Color.orange : Color.secondary)
            }
        }
        // After the new location (#107, 2026-12-04), as the radar's screen
        // and its setup page do. The home airport over 75 nm away: the radar
        // doesn't switch on its own, so ask, naming the nearest with its
        // distance, the next two as alternatives, and keeping it as the other
        // choice. Nearer: it stays, with the nearest offered a tap away, and
        // the owner told when the radar had none and chose the nearest. A
        // dismissal keeps it; the deferred call lets a button's own answer,
        // which comes first, win.
        .confirmationDialog(Self.airportTitle(setup.airportQuestion), isPresented: Binding(
            get: { setup.airportQuestion != nil },
            set: { if !$0 { DispatchQueue.main.async { setup.answerAirport(nil) } } }),
                            titleVisibility: .visible, presenting: setup.airportQuestion) { q in
            if q.stale, let first = q.nearest.first {
                Button("Switch to \(first.short)") { setup.answerAirport(first.code) }
            }
            ForEach(q.stale ? Array(q.nearest.dropFirst()) : q.nearest) { a in
                Button("Use \(a.short)") { setup.answerAirport(a.code) }
            }
            Button("Keep \(q.home.code)", role: .cancel) { setup.answerAirport(nil) }
        } message: { q in
            Text(Self.airportMessage(q))
        }
    }

    static func airportTitle(_ q: RadarSetup.AirportQuestion?) -> String {
        q?.stale == false ? "Home airport" : "Change the home airport?"
    }

    static func airportMessage(_ q: RadarSetup.AirportQuestion) -> String {
        let named = { (a: RadarSetup.AirportChoice) in a.name.map { "\($0) (\(a.code))" } ?? a.code }
        let away = { (a: RadarSetup.AirportChoice) in a.distanceNm.map { ", \(Int($0.rounded())) nm away" } ?? "" }
        guard q.stale else {
            let lead = q.picked
                ? "No home airport was set, so the radar chose the nearest, \(named(q.home))\(away(q.home))."
                : "The home airport stays \(named(q.home))\(away(q.home))."
            return lead + " Or use one of the nearest."
        }
        let far = q.home.distanceNm.map { " is \(Int($0.rounded())) nm from the radar's new location" } ?? " is far from the radar's new location"
        var text = "\(q.home.code)\(far)."
        if let n = q.nearest.first {
            text += " The nearest airport is \(named(n))\(away(n))."
        }
        return text
    }

    private var wifiStep: some View {
        Form {
            Section {
                ForEach(setup.networks) { n in
                    Button {
                        setup.ssid = n.ssid
                        pskFocused = n.secured != false
                    } label: {
                        HStack {
                            Text(n.ssid).foregroundStyle(.primary)
                            Spacer()
                            if setup.ssid == n.ssid { Image(systemName: "checkmark") }
                            if n.secured != false { Image(systemName: "lock.fill").foregroundStyle(.secondary) }
                        }
                    }
                }
                Button(setup.busy ? "Looking…" : "Look again") { Task { await setup.scan() } }
                    .disabled(setup.busy)
            } header: {
                Text("Your home WiFi")
            } footer: {
                if setup.networks.isEmpty && !setup.busy {
                    Text("The radar didn't see any networks. Type yours below.")
                }
            }
            Section {
                TextField("Network name", text: $setup.ssid)
                    .textInputAutocapitalization(.never)
                    .autocorrectionDisabled()
                SecureField("Password", text: $setup.psk)
                    .focused($pskFocused)
                    .submitLabel(.join)
                    .onSubmit { Task { await setup.join() } }
            } footer: {
                VStack(alignment: .leading, spacing: 6) {
                    // Why the last try didn't work, from the radar (#112, 2026-12-05).
                    if let why = setup.wifiProblem {
                        Text(why).foregroundStyle(.orange)
                    }
                    Text("The radar joins this network and your phone goes back to it. The password goes only to the radar.")
                }
            }
            Section {
                Button("Join") { Task { await setup.join() } }
                    .disabled(setup.ssid.isEmpty || setup.busy)
            }
        }
    }

    // Everything the owner needs to know at the end is on this screen
    // (2026-11-15), not in an alert that would come up under it: whether the
    // radar has a location, and whether it is told where this phone is.
    private var doneStep: some View {
        ScrollView {
            VStack(spacing: 18) {
                Image(systemName: "checkmark.circle.fill").font(.system(size: 56)).foregroundStyle(.green)
                Text("\(setup.name.isEmpty ? "Your radar" : setup.name) is set up").font(.title2.bold())
                Text(setup.detail.isEmpty
                     ? "It's on your WiFi and paired with this phone. Its alerts will come here."
                     : setup.detail)
                    .multilineTextAlignment(.center).foregroundStyle(.secondary)
                if let use = setup.use { Text(use.setLine) }
                // The radar's place as its settings have it (#108, 2026-12-04):
                // the address it was picked from, when it was, beside the
                // coordinates. Only here, on the owner's own phone during
                // setup: never on a public page or through the relay.
                if let p = setup.settingsPlace {
                    VStack(alignment: .leading, spacing: 4) {
                        LabeledContent("Location", value: p.coordinates)
                        if let a = p.address {
                            Text(a).font(.footnote).foregroundStyle(.secondary)
                        } else if p.fromPhone {
                            // as the radar's own settings say it (#109, 2026-12-04)
                            Text("From this phone's location").font(.footnote).foregroundStyle(.secondary)
                        }
                        if let code = p.airport {
                            LabeledContent("Home airport", value: code)
                        }
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                } else if !setup.radarLocated {
                    Text("The radar has no location yet. Set it on the radar's own screen, under Settings.")
                        .multilineTextAlignment(.center)
                }
                VStack(alignment: .leading, spacing: 6) {
                    Toggle("Share this phone's location with this radar", isOn: Binding(
                        get: { setup.sharingWithRadar },
                        set: { setup.sharePhoneLocation($0) }))
                    Text(setup.sharingWithRadar
                         ? "While Approaching me or alerts near you are on, this radar learns where this phone is, encrypted for it alone."
                         : "This radar isn't told where this phone is, so it alerts only near itself. Change it in Settings › Paired radars.")
                        .font(.footnote).foregroundStyle(.secondary)
                }
                .padding(.top, 8)
                passwordSection
                    .padding(.top, 8)
                Button("Done") { setup.cancel() }
                    .buttonStyle(.borderedProminent)
                    .padding(.top, 8)
            }
            .padding(32)
        }
    }

    static let passwordExplainer = "This phone made a password for the radar when it set it up, and keeps it to itself. It unlocks the radar's setup web page, which has what this app doesn't, such as FlightAware sharing, fleets and the public page. Choose one you'll remember to sign in there."
    static let passwordElsewhere = "The radar's setup web page has a password this phone made and keeps to itself. To sign in there, set one on the radar's own screen: Device setup › Admin password."

    /// The setup page's password (#142, 2026-12-13): offered only while this
    /// phone can reach the radar on the home network, over the session
    /// pinned to its certificate; otherwise where else to set it.
    @ViewBuilder private var passwordSection: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("Setup page password").font(.headline)
            if setup.passwordChanged {
                Label("Password changed. Sign in to the radar's setup page with it; this phone keeps it too.", systemImage: "checkmark.circle")
                    .font(.footnote)
            } else if setup.canChoosePassword {
                Text(Self.passwordExplainer).font(.footnote).foregroundStyle(.secondary)
                if choosingPassword {
                    SecureField("New password", text: $newPassword)
                        .textContentType(.newPassword)
                        .textFieldStyle(.roundedBorder)
                    SecureField("Again", text: $againPassword)
                        .textContentType(.newPassword)
                        .textFieldStyle(.roundedBorder)
                    if !againPassword.isEmpty && againPassword != newPassword {
                        Text("The two don't match.").font(.footnote).foregroundStyle(.orange)
                    }
                    Button {
                        Task {
                            await setup.choosePassword(newPassword)
                            if setup.passwordChanged { newPassword = ""; againPassword = ""; choosingPassword = false }
                        }
                    } label: {
                        HStack { Text("Save password"); if setup.passwordBusy { ProgressView() } }
                    }
                    .buttonStyle(.bordered)
                    .disabled(setup.passwordBusy || newPassword != againPassword
                              || !RadarSetup.passwordLength.contains(newPassword.unicodeScalars.count))
                } else {
                    Button("Choose a password") { choosingPassword = true }
                        .buttonStyle(.bordered)
                }
            } else {
                Text(Self.passwordElsewhere).font(.footnote).foregroundStyle(.secondary)
            }
            if let p = setup.passwordProblem {
                Text(p).font(.footnote).foregroundStyle(.orange)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    private func failedStep(_ why: String) -> some View {
        VStack(spacing: 18) {
            Image(systemName: "exclamationmark.triangle.fill").font(.system(size: 48)).foregroundStyle(.orange)
            Text(why).multilineTextAlignment(.center)
            Button("Close") { setup.cancel() }
                .buttonStyle(.bordered)
        }
        .padding(32)
    }
}
