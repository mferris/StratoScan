import SwiftUI

/// The screens for setting up a new radar from the app (roadmap 2.18). The
/// work is in RadarSetup; this only shows where it has got to and asks for
/// the things the phone can't know or mustn't decide: a name, whether the
/// radar's location is taken from this phone, and the home WiFi password.
struct RadarSetupView: View {
    @ObservedObject var setup: RadarSetup
    @FocusState private var pskFocused: Bool

    var body: some View {
        NavigationStack {
            Group {
                switch setup.step {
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
        case .claiming, .details: return "Step 2 of 5"
        case .switching, .pairing: return "Step 4 of 5"
        case .finding: return "Step 5 of 5"
        default: return ""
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
                Text("Shown on its screen and on phones paired with it, such as \"Raleigh\" or \"Mom's radar\". It isn't shown on its public page. You can change it later on the radar.")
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
                        ? "The radar's home airport is checked against it next. To change the location later, use its screen, under Settings."
                        : "Only when you tap it, this phone's exact position is sent once to the radar, over this network, as the radar's own location. Or set it later on the radar's screen, which can search for an address. Its time zone and region were set from this phone's settings."))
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
                         ? "While Approaching me, or nearby alerts about where you are, is on, this radar is told where this phone is, encrypted so only it can read it."
                         : "This radar is not told where this phone is. It alerts about aircraft near itself, not near you. This switch is also on its page under Settings › Paired radars.")
                        .font(.footnote).foregroundStyle(.secondary)
                }
                .padding(.top, 8)
                Button("Done") { setup.cancel() }
                    .buttonStyle(.borderedProminent)
                    .padding(.top, 8)
            }
            .padding(32)
        }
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
