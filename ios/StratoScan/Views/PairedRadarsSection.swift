import SwiftUI

/// Settings section: the radars this phone gets alerts from.
struct PairedRadarsSection: View {
    @EnvironmentObject private var pairing: PairingStore
    @ObservedObject private var reporter = ApproachReporter.shared
    /// Owned by SettingsView, which presents the scanner. Presented from
    /// here, inside the Form, it was dismissed as soon as it appeared: a
    /// list redraws its rows (Settings follows the live radar), and a sheet
    /// attached to a row goes with it.
    @Binding var scanning: Bool
    static let scanLabel = "Scan a radar's code"
    /// What this phone's radars call it; empty is its model (PhoneName).
    @State private var phoneName = PhoneName.custom ?? ""
    /// The name in use, kept here so the words under the section follow a save.
    @State private var listedAs = PhoneName.current
    @State private var named = PhoneName.custom != nil

    /// Kept, and its radars told, when it has changed.
    private func saveName() {
        let typed = PhoneName.clean(phoneName)
        guard typed != PhoneName.custom else { return }
        PhoneName.custom = typed
        phoneName = typed ?? ""
        listedAs = PhoneName.current
        named = typed != nil
        if !pairing.radars.isEmpty { PushManager.shared.nameChanged() }
    }

    var body: some View {
        Section {
            ForEach(pairing.radars) { radar in
                NavigationLink {
                    RadarDetailView(radar: radar, scanning: $scanning)
                } label: {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(radar.name)
                        Text("Paired \(radar.pairedAt.formatted(date: .abbreviated, time: .omitted))")
                            .font(.caption).foregroundColor(.secondary)
                        if let issue = pairing.publicAddressDown[radar.unit] {
                            Text(issue.lastRepair.map { "Public address down; repaired at \($0.formatted(date: .omitted, time: .shortened)), coming back" }
                                 ?? "Public address down; the radar will repair it")
                                .font(.caption).foregroundColor(.orange)
                        }
                    }
                }
            }
            // Listed by the relay but never paired here (2026-10-26): no
            // radar gets this phone's location until it is settled.
            ForEach(reporter.strangers, id: \.self) { unit in
                VStack(alignment: .leading, spacing: 4) {
                    Text("A radar this phone didn't pair with").foregroundColor(.orange)
                    Text("Listed for this phone (id begins \(unit.prefix(8))). No radar gets your location until you settle it: if it's yours, pair it again; if not, unpair it.")
                        .font(.caption).foregroundColor(.secondary)
                    Button("Unpair it", role: .destructive) { Task { await pairing.unpair(stranger: unit) } }
                        .disabled(pairing.busy)
                }
            }
            if PairingScannerView.isAvailable {
                Button(Self.scanLabel) { scanning = true }
            }
            // A radar lists its paired phones by name, and iOS gives every
            // app the same one, "iPhone": this is how two are told apart.
            LabeledContent("This phone") {
                TextField(PhoneName.model, text: $phoneName)
                    .multilineTextAlignment(.trailing)
                    .autocorrectionDisabled()
                    .submitLabel(.done)
                    .onSubmit { saveName() }
            }
            .onDisappear { saveName() }
            if pairing.busy { ProgressView() }
            // Said here while Settings is open; ContentView says it otherwise.
            if let msg = pairing.message {
                Text(msg).font(.callout).foregroundColor(.secondary)
            }
        } header: {
            Text("Paired radars")
        } footer: {
            Text(pairing.radars.isEmpty
                 ? "Scan the code on a new radar's first screen, or under Settings › Phone & Watch. Radars list this phone as \(listedAs)."
                 : "Radars list this phone as \(listedAs); "
                   + (named ? "clear the name to use its model." : "rename it above if you have two alike."))
        }
        .task {
            await pairing.refresh()
            await pairing.refreshNames()
        }
        .onDisappear { pairing.message = nil }
    }
}

/// One paired radar: rename it, or stop its alerts.
struct RadarDetailView: View {
    @EnvironmentObject private var pairing: PairingStore
    @Environment(\.dismiss) private var dismiss
    @ObservedObject private var watchAlerts = WatchListReporter.shared
    let radar: PairingStore.Radar
    /// SettingsView's, which presents the scanner.
    @Binding var scanning: Bool
    @State private var name = ""
    @State private var confirming = false
    @State private var visits: Visits?
    @State private var sharesLocation = true

    /// The public page's visitor counts, from the radar itself (its setup
    /// server, LAN only), so only at home.
    struct Visits: Decodable {
        struct Day: Decodable { let views: Int?; let unique: Int?; let app_minutes: Int? }
        let available: Bool?
        let today: Day?
        let days: [Day]?
        let basis: String?
    }

    var body: some View {
        Form {
            Section {
                TextField(radar.name, text: $name)
                    .onSubmit { pairing.rename(radar, to: name) }
            } header: {
                Text("Name")
            } footer: {
                Text(radar.ownName == true
                     ? "Your name for it, on this phone. Clear it to use the name set on the radar."
                     : "The name set on the radar. Type your own to use it on this phone instead.")
            }
            if watchAlerts.mustScan(radar.unit) {
                Section {
                    Text(WatchAlertWords.scanAgain)
                    if PairingScannerView.isAvailable {
                        Button(PairedRadarsSection.scanLabel) { scanning = true }.disabled(pairing.busy)
                    }
                    if let msg = pairing.message { Text(msg).font(.callout).foregroundColor(.secondary) }
                }
            }
            // This phone's location, radar by radar (SR-06, 2026-11-15): a
            // radar set up from the phone starts without it.
            Section {
                Toggle("Share this phone's location", isOn: Binding(
                    get: { sharesLocation },
                    set: { sharesLocation = $0; pairing.setShareLocation($0, unit: radar.unit) }))
            } footer: {
                Text(sharesLocation
                     ? "While Approaching me or alerts near you are on, this radar learns where this phone is, encrypted for it alone."
                     : "This radar alerts only about aircraft near itself, not near you.")
            }
            if let v = visits {
                Section {
                    if v.available == true, let t = v.today {
                        LabeledContent("Page views today", value: "\(t.views ?? 0)")
                        if v.basis == "visitors" {
                            LabeledContent("Visitors today", value: "\(t.unique ?? 0)")
                        }
                        LabeledContent("Page views, last 7 days", value: "\((v.days ?? []).suffix(7).reduce(0) { $0 + ($1.views ?? 0) })")
                        LabeledContent("Your app away from home today", value: "\(t.app_minutes ?? 0) min")
                    } else {
                        Text("This radar doesn't count visitors yet; it needs a software update.")
                            .foregroundStyle(.secondary)
                    }
                } header: {
                    Text("Visitors to its public page")
                } footer: {
                    Text("Counts only: no cookies, and nothing that identifies anyone. More on the radar: Settings › Statistics › Public page visitors.")
                }
            }
            Section {
                Button("Unpair this radar", role: .destructive) { confirming = true }
            } footer: {
                Text("This phone stops getting its alerts. Pair again any time from the radar's screen.")
            }
        }
        .navigationTitle(radar.name)
        .onAppear {
            name = radar.name
            sharesLocation = radar.shareLocation != false
        }
        .task {
            guard let host = radar.host, let url = URL(string: "http://\(host)/setup/api/visits"),
                  let (data, resp) = try? await URLSession.radar.data(for: URLRequest(url: url, timeoutInterval: 4)),
                  (resp as? HTTPURLResponse)?.statusCode == 200 else { return }
            visits = try? JSONDecoder().decode(Visits.self, from: data)
        }
        .onDisappear { pairing.rename(radar, to: name) }
        .confirmationDialog("Stop alerts from \(radar.name)?", isPresented: $confirming, titleVisibility: .visible) {
            Button("Unpair", role: .destructive) {
                Task {
                    await pairing.unpair(radar)
                    dismiss()
                }
            }
        }
    }
}
