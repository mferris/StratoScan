import SwiftUI

struct SettingsView: View {
    @ObservedObject var viewModel: RadarViewModel
    @ObservedObject var location: PhoneLocation
    /// Opens "My flights and aircraft" once this screen has closed.
    var openWatches: (() -> Void)? = nil
    @Environment(\.dismiss) private var dismiss
    @EnvironmentObject private var pairing: PairingStore
    @EnvironmentObject private var setup: RadarSetup
    @ObservedObject private var watchAlerts = WatchListReporter.shared
    @State private var scanning = false
    @AppStorage(SantaRide.enabledKey) private var showSanta = true
    @State private var baseURL: String = APIConfig.baseURL
    @State private var awayURL: String = APIConfig.awayURL ?? ""

    var body: some View {
        NavigationView {
            Form {
                Section {
                    StratoScanLogo(height: 36)
                        .frame(maxWidth: .infinity)
                        .padding(.vertical, 4)
                }
                .listRowBackground(Color.clear)
                PairedRadarsSection(scanning: $scanning)
                if !pairing.radars.isEmpty {
                    AlertsSection()
                    WatchAlertsSection()
                } else {
                    // Alerts used to be a section that wasn't there: nothing
                    // said they exist, or what they need.
                    Section {
                        NavigationLink("What a radar adds") { RadarInvite(viewModel: viewModel, afterDemo: { dismiss() }) }
                    } header: {
                        Text("Alerts")
                    } footer: {
                        Text("Alerts come from a StratoScan radar: emergencies, notable aircraft, low passes. Pair one above to turn them on.")
                    }
                }
                if let openWatches {
                    // The watched flights (#161): their list is a screen of
                    // its own, over the map.
                    Section {
                        Button("My flights and aircraft") { dismiss(); openWatches() }
                    } footer: {
                        // told of with the app closed too, once that is on (#159)
                        if watchAlerts.covering {
                            Text("A flight you are taking or meeting, followed on the map.")
                        } else {
                            Text("A flight you are taking or meeting, followed on the map. For now StratoScan can only tell you about it while it is open on screen.")
                        }
                    }
                }
                UseSection()
                FlightTimesSection()
                ThemeSection()
                WeatherSection()

                Section {
                    LabeledContent("At home") {
                        TextField("http://raspberrypi.local", text: $baseURL)
                            .multilineTextAlignment(.trailing)
                            .keyboardType(.URL).autocapitalization(.none).disableAutocorrection(true)
                    }
                    if let host = pairedHost, baseURL != "http://\(host)" {
                        Button("Use this radar's home address (\(host))") { baseURL = "http://\(host)" }
                    }
                    LabeledContent("Away") {
                        TextField("https://… (optional)", text: $awayURL)
                            .multilineTextAlignment(.trailing)
                            .keyboardType(.URL).autocapitalization(.none).disableAutocorrection(true)
                    }
                    // A different public address from the radar at home is
                    // only offered, never swapped in (2026-10-26).
                    if let offered = APIConfig.awayOffered, awayURL != offered {
                        Button("Use the address your radar gives (\(URL(string: offered)?.host ?? offered))") { awayURL = offered }
                    }
                    LabeledContent("Using now", value: viewModel.isDemo ? "Demo" : (viewModel.viaAway ? "Away address" : "Home address"))
                } header: {
                    Text("Radar view")
                } footer: {
                    Text("Home: on your WiFi. Away: the radar's public page (setup › Remote access).")
                }

                // One switch for the app's own use of the location (#211,
                // 2026-12-17). The alerts' and the setup's are theirs.
                Section {
                    Toggle("Use my location", isOn: $location.inUse)
                    if location.allowed && location.denied {
                        Button("Turn it on in this device's Settings") { location.turnOn() }
                    }
                    // "Allow Once" is over: the switch is on, but nothing is asked (#211)
                    if location.lapsed {
                        Button("Ask for my location again") { location.turnOn() }
                    }
                } header: {
                    Text("Your location")
                } footer: {
                    Text("Shows the aircraft around you, and aims the Compass and Sky view. Off, the app doesn't ask for it, and with no radar the map opens where it last was. Alerts about where you are, and setting up a radar, have choices of their own, which this doesn't change.")
                }

                Section {
                    Toggle("Aircraft from the public network", isOn: $viewModel.networkOn)
                } header: {
                    Text("Public network")
                } footer: {
                    Text("Aircraft from \(NetworkCredit.current.name). StratoScan's service is told only an area within about 30 miles of you or the map.")
                }

                Section {
                    Toggle("Airline marks", isOn: Binding(get: { AirlineLogos.enabled }, set: { AirlineLogos.enabled = $0 }))
                } footer: {
                    Text("Airline logos via Google and DuckDuckGo; nothing about you is sent. Logos are trademarks.")
                }

                if Santa.inSeason(Date()) {
                    Section {
                        Toggle("Santa", isOn: $showSanta)
                    } footer: {
                        Text("Worked out on your phone. Nothing is sent.")
                    }
                }

                Section {
                    Toggle("Demo mode", isOn: Binding(get: { viewModel.isDemo }, set: { viewModel.setDemo($0) }))
                } footer: {
                    Text("Plays a few minutes of traffic recorded near RDU airport, with no radar and no network.")
                }

                Section {
                    NavigationLink("About & credits") { CreditsView() }
                }
            }
            // Whether alerts with the app closed (#159) may be offered. On the
            // form, which is always there: their section is empty until then.
            // Asked again when a radar is paired under this screen.
            .task(id: WatchAlertsSection.onTheMap(pairing)) {
                if let unit = WatchAlertsSection.onTheMap(pairing) { await watchAlerts.look(unit: unit) }
            }
            // Saved however the sheet closes, Done or a swipe down.
            .onDisappear { save() }
            // Pairing and unpairing change the addresses under this screen:
            // its copies of them, written back on closing, undid an unpair.
            .onChange(of: pairing.radars.count) { _, _ in
                baseURL = APIConfig.baseURL
                awayURL = APIConfig.awayURL ?? ""
            }
            .navigationTitle("Settings")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .confirmationAction) {
                    Button("Done") { dismiss() }
                }
            }
        }
        // one column even on a wide screen (the iPhone Duo unfolded, #101),
        // never a sidebar with an empty page beside it
        .navigationViewStyle(.stack)
        .fullScreenCover(isPresented: $scanning) {
            ZStack(alignment: .topTrailing) {
                PairingScannerView { url in
                    scanning = false
                    // Scanned on purpose from this screen: that is the confirmation.
                    if let link = PairingStore.parse(url) {
                        Task { await pairing.pair(link, fromOutside: false) }
                    } else {
                        // A new radar's setup code. Settings closes so the
                        // setup screens (presented from the root) can show.
                        dismiss()
                        Task {
                            // after Settings has gone: one screen can't present over another closing
                            try? await Task.sleep(for: .milliseconds(700))
                            // Scanned on purpose: that's the yes, when the code
                            // names the radar's certificate. One without is
                            // asked about first, and one whose certificate is
                            // not written as one is refused (2026-11-15).
                            setup.scanned(url, pairing: pairing)
                        }
                    }
                }
                .ignoresSafeArea()
                Button {
                    scanning = false
                } label: {
                    Image(systemName: "xmark").font(.headline).padding(14)
                        .background(.ultraThinMaterial, in: Circle())
                }
                .padding()
                .accessibilityLabel("Close")
            }
            .overlay(alignment: .bottom) {
                // Says where the code is, not only to point at it (#123: a
                // tester with a radar couldn't find it).
                VStack(spacing: 6) {
                    Text("Point at the code on the radar's screen")
                        .font(.callout.weight(.semibold))
                    Text("Set up already: tap ⚙ › Phone & Watch › Pair a phone. A new radar shows the code on its first screen.")
                        .font(.footnote)
                        .foregroundStyle(.secondary)
                }
                .multilineTextAlignment(.center)
                .frame(maxWidth: 420)
                .padding(.horizontal, 18).padding(.vertical, 12)
                .background(.ultraThinMaterial, in: RoundedRectangle(cornerRadius: 18, style: .continuous))
                .padding(.horizontal, 20)
                .padding(.bottom, 40)
            }
        }
    }
}

extension SettingsView {
    /// The home address learned when the first radar was paired (its QR code carries it).
    private var pairedHost: String? { pairing.radars.compactMap(\.host).first }

    private func save() {
        let t = baseURL.trimmingCharacters(in: .whitespacesAndNewlines)
        if !t.isEmpty {
            let v = t.hasPrefix("http://") || t.hasPrefix("https://") ? t : "http://\(t)"
            if v != APIConfig.baseURL { APIConfig.baseURL = v }
        }
        let a = awayURL.trimmingCharacters(in: .whitespacesAndNewlines)
        let away = a.isEmpty ? nil : (a.hasPrefix("https://") ? a : "https://\(a)")
        if away != APIConfig.awayURL { APIConfig.awayURL = away }
        WatchSync.shared.push()
    }
}

#Preview {
    SettingsView(viewModel: RadarViewModel(), location: PhoneLocation()).environmentObject(PairingStore()).environmentObject(PushManager.shared)
        .environmentObject(RadarSetup())
}


/// What the person uses StratoScan for (#242): asked on the first launch,
/// and changed here. A phone already in use has said nothing until it does.
private struct UseSection: View {
    @AppStorage(Use.key) private var stored: String?

    var body: some View {
        Section {
            Picker(Use.settingsTitle, selection: Binding(get: { Use.read(stored) }, set: { if let u = $0 { stored = u.rawValue } })) {
                if Use.read(stored) == nil { Text("Not set").tag(Use?.none) }
                ForEach(Use.allCases, id: \.self) { Text($0.title).tag(Use?.some($0)) }
            }
        } footer: {
            Text(Use.settingsFoot)
        }
    }
}


/// The airline's times for a watched flight (docs/flight-lookups.md), under
/// the watch lines: on unless turned off. They come only to the relay
/// owner's own phones; on any other the relay says no and nothing changes. Off, a flight is added with the
/// route from route records, as before, and nothing is looked up.
private struct FlightTimesSection: View {
    @AppStorage(FlightSearch.timesSwitchKey) private var flightTimes = true

    var body: some View {
        Section {
            Toggle("Look up flight times", isOn: $flightTimes)
        } footer: {
            Text("Searches for a flight and shows its airline times, gate and delays in your list of flights, never on the map. Only on the relay owner's own phones. The relay asks AeroDataBox, never with your location or your note, and keeps nothing; this phone keeps the times six days at most. Informational only, not for navigation. Off, a flight is added with the route from route records, as before.")
        }
    }
}


/// The color theme (#43): the radar's four, Daylight first and by default.
private struct ThemeSection: View {
    @AppStorage(Palette.storageKey) private var themeID = Palette.daylight.id

    var body: some View {
        Section {
            ForEach(Palette.all) { p in
                Button { themeID = p.id } label: {
                    HStack(spacing: 12) {
                        // a small preview: the theme's background, ring and sweep
                        ZStack {
                            Circle().fill(p.bg)
                            Circle().stroke(p.ringBright, lineWidth: 2)
                            Circle().trim(from: 0, to: 0.12).stroke(p.sweep, lineWidth: 6).rotationEffect(.degrees(-90))
                        }
                        .frame(width: 30, height: 30)
                        VStack(alignment: .leading, spacing: 2) {
                            Text(p.name).foregroundColor(.primary)
                            Text(p.detail).font(.caption).foregroundColor(.secondary)
                        }
                        Spacer()
                        if p.id == themeID { Image(systemName: "checkmark").foregroundColor(.accentColor) }
                    }
                }
            }
        } header: {
            Text("Color theme")
        } footer: {
            Text("The same themes as the radar's screen. The Watch and widgets stay dark.")
        }
    }
}


/// Weather on the map (#42, #130, #134), as on the radar's screen: NOAA's
/// quality-controlled weather radar, rain and snow only, in the US only.
private struct WeatherSection: View {
    @AppStorage("stratoscan.storms") private var storms = true
    @AppStorage(WeatherRadar.sourceKey) private var source = WeatherRadar.Source.nws.rawValue

    var body: some View {
        Section {
            Toggle(isOn: $storms) {
                VStack(alignment: .leading, spacing: 2) {
                    Text("Rain and storms")
                    Text("NOAA's quality-controlled weather radar under the aircraft: rain and snow only (IEM's while NOAA is down)")
                        .font(.caption).foregroundColor(.secondary)
                }
            }
        } header: {
            Text("Weather")
        } footer: {
            if storms && source == WeatherRadar.Source.outside.rawValue {
                Text("Weather radar covers the US, so the map here has none.")
            } else {
                Text("Weather radar covers the US.")
            }
        }
    }
}
