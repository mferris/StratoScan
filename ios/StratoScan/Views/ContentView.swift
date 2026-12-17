import SwiftUI
import WidgetKit

struct ContentView: View {
    @Environment(\.scenePhase) private var scenePhase
    @StateObject private var viewModel = RadarViewModel()
    @StateObject private var location = PhoneLocation()
    @State private var showSky = false
    /// The aircraft Sky view was opened to find, if any.
    @State private var skyFocus: String?
    @State private var showLogbook = false
    @State private var showSettings = false
    @State private var showInvite = false
    /// The addresses the radar view last read, to notice when they change.
    @State private var radarRead: String?
    /// The invitation on the radar screen, put away by its owner. What a
    /// radar adds stays in Settings and behind the logbook's button.
    @AppStorage("stratoscan.inviteDismissed") private var inviteDismissed = false
    /// The first launch without a radar says what the app does and why it
    /// asks for location before iOS asks (#119). Once answered, never again.
    @AppStorage("stratoscan.welcomed") private var welcomed = false
    @State private var showWelcome = false
    /// Where the screen's controls and words are, for the tags to keep
    /// clear of (#121): they slid under the header and hid RESET VIEW.
    @State private var keepOut: [CGRect] = []
    /// A word under the header after the location arrow (#121).
    @State private var arrowNote: String?
    // Wall mode's "LEAVE WALL MODE" label: shown for a while after each tick.
    @State private var wallHintShown = false
    @State private var wallHintTick = 0
    @State private var showCredits = false
    @EnvironmentObject private var pairing: PairingStore
    @EnvironmentObject private var setup: RadarSetup
    @Environment(\.horizontalSizeClass) private var sizeClass
    /// iPad (#39): a full-screen radar with no controls, the screen kept awake.
    @AppStorage("stratoscan.wallMode") private var wallMode = false
    /// The color theme (#43): Daylight unless chosen otherwise.
    @AppStorage(Palette.storageKey) private var themeID = Palette.daylight.id
    private var pal: Palette { Palette.named(themeID) }
    /// Weather on the map (#42): as the radar's default, storms on.
    @AppStorage("stratoscan.storms") private var showStorms = true
    /// Which weather source the map last drew (#130, #134): NOAA NWS's
    /// quality-controlled radar, IEM's NEXRAD tiles while NOAA fails, or none
    /// outside the US.
    @AppStorage(WeatherRadar.sourceKey) private var weatherSource = WeatherRadar.Source.nws.rawValue

    /// An iPad, or any window wide enough to be treated like one.
    private var isPad: Bool { sizeClass == .regular }
    /// Wall mode is for an iPad on a wall, so it goes by the device, not the
    /// window: a large iPhone turned sideways is also "regular" width, and a tap
    /// on the wall-mode button there left the phone with no controls at all
    /// (seen 2026-10-12: only a faint way out, top right, easy to miss).
    private var canWallMode: Bool { UIDevice.current.userInterfaceIdiom == .pad }
    private var inWallMode: Bool { wallMode && canWallMode }
    /// Text and controls, scaled up on the bigger screen.
    private var ui: CGFloat { isPad ? 1.4 : 1 }

    var body: some View {
        GeometryReader { geo in
            // The whole screen, edges and all: the map under everything, the
            // radar's ring a line on it, the aircraft, trails and labels over
            // it (roadmap 2.22). The iPad's details panel sits over the right
            // of the picture (#39).
            let panelW = min(420, geo.size.width * 0.42)
            let full = CGSize(width: geo.size.width + geo.safeAreaInsets.leading + geo.safeAreaInsets.trailing,
                              height: geo.size.height + geo.safeAreaInsets.top + geo.safeAreaInsets.bottom)
            let radius = Double(RadarView.radius(full))
            // Read when a sheet closes (#101): see RadarViewModel.detailsInPanel.
            let _ = (viewModel.detailsInPanel = isPad)

            ZStack {
                pal.bg.ignoresSafeArea()

                MapBackgroundView(
                    center: viewModel.viewCentre,
                    zoom: Geo.zoomForRange(rangeNm: viewModel.rangeNm, lat: viewModel.viewCentre.lat, pixels: radius),
                    runwayGeoJSON: viewModel.runwayGeoJSON,
                    palette: pal,
                    showStorms: showStorms
                )
                // The kiosk's --map-filter for the chosen theme (Palette).
                .mapFilter(pal.mapFilter)
                .ignoresSafeArea()

                RadarView(viewModel: viewModel, uiScale: ui, keepOut: keepOut)
                    .ignoresSafeArea()

                // The logo and the lines under it move with the buttons, and
                // fit the room the buttons leave (ClearOfScreenCorners).
                let corners = ClearOfScreenCorners.extra(geo.safeAreaInsets)
                VStack {
                    hud(geo.size.width - corners.leading - corners.trailing).keepsTagsOut()
                    Spacer()
                    if wantsInvite { invitePill.keepsTagsOut() }
                    footer(geo).keepsTagsOut()
                }
                .padding(.top, 8)
                .clearOfScreenCorners()

                if inWallMode && nightNow {
                    // After dark the wall radar dims, as the kiosk does (its
                    // --night-dim, 55%): an overlay, not the iPad's brightness,
                    // which would stay changed after leaving the app.
                    Color.black.opacity(0.55).ignoresSafeArea().allowsHitTesting(false)
                }
                if inWallMode {
                    // Wall mode: one quiet way out, top right. It says what
                    // it is when wall mode starts, when the app opens in it,
                    // and after any tap (#123: a tester stuck in wall mode
                    // saw no Settings and took the old faint icon for map
                    // furniture).
                    VStack {
                        HStack {
                            Spacer()
                            Button { wallMode = false } label: {
                                HStack(spacing: 8) {
                                    Image(systemName: "arrow.down.right.and.arrow.up.left")
                                    // the words only where they clear the centered
                                    // logo: a narrow Split View window keeps the icon
                                    if wallHintShown && geo.size.width >= 600 {
                                        Text("LEAVE WALL MODE")
                                            .font(.system(size: 12 * ui, weight: .semibold, design: .monospaced))
                                            .tracking(1.5)
                                            .fixedSize()
                                    }
                                }
                                .foregroundColor(pal.text.opacity(wallHintShown ? 0.95 : 0.8))
                                .padding(.horizontal, 14).padding(.vertical, 11)
                                .background(pal.bg.opacity(0.85), in: Capsule())
                                // an outline, so it reads as a button on any map, light or dark
                                .overlay(Capsule().strokeBorder(pal.text.opacity(0.3), lineWidth: 1))
                                .padding(6)
                            }
                            .keepsTagsOut()
                            .accessibilityLabel("Leave wall mode")
                        }
                        Spacer()
                    }
                    .clearOfScreenCorners()
                } else {
                VStack {
                    HStack(spacing: ContentView.barSpacing) {
                        // Labels: compact → full → off.
                        Button {
                            viewModel.labelMode = viewModel.labelMode.next
                        } label: {
                            Image(systemName: viewModel.labelMode.symbol)
                                .topBarIcon(pal)
                        }
                        .accessibilityLabel("Labels: \(viewModel.labelMode.rawValue)")
                        // Center on me, as in Apple Maps: the "YOU" dot shows
                        // whenever location is on (this, the compass, Sky view
                        // or "Approaching me" can turn it on); this button
                        // centers the view on it, and back on the radar. Away
                        // from the radar it is the switch between the sky
                        // around you and your radar's (roadmap 2.21).
                        Button {
                            location.start()
                            viewModel.tapLocationArrow()
                            let note = viewModel.restsOnPhone || viewModel.centreOnMe
                                ? (location.denied ? "LOCATION IS OFF FOR STRATOSCAN" : "AROUND YOU · \(rangeText)")
                                : (viewModel.isDemo ? "BACK TO THE DEMO" : "BACK TO YOUR RADAR")
                            withAnimation { arrowNote = note }
                        } label: {
                            Image(systemName: viewModel.onPhone ? "location.fill" : "location")
                                .topBarIcon(pal, tint: viewModel.onPhone ? Color(hex: "#93c5fd") : nil)
                        }
                        .accessibilityLabel(viewModel.hasRadar && viewModel.centreOnMe ? "Center on the radar" : "Center on me")
                        .help(viewModel.hasRadar ? "Center on me, or back on the radar" : "Back to the aircraft around you")
                        // Sky view: the aircraft over the camera image (roadmap 2.5).
                        Button { skyFocus = nil; showSky = true } label: {
                            Image(systemName: "binoculars")
                                .topBarIcon(pal)
                        }
                        .accessibilityLabel("Sky view")
                        Spacer()
                        // The logbook: what this radar has seen (roadmap 2.5).
                        Button { showLogbook = true } label: {
                            Image(systemName: "book.closed")
                                .topBarIcon(pal)
                        }
                        .accessibilityLabel("Logbook")
                        if canWallMode {
                            // Wall mode: an iPad as a second radar screen.
                            Button { wallMode = true } label: {
                                Image(systemName: "arrow.up.left.and.arrow.down.right")
                                    .topBarIcon(pal)
                            }
                            .accessibilityLabel("Wall mode")
                        }
                        Button {
                            showSettings = true
                        } label: {
                            Image(systemName: "gearshape")
                                .topBarIcon(pal)
                        }
                    }
                    .font(.system(size: 17 * ui))
                    Spacer()
                }
                .clearOfScreenCorners()
                }

                // iPad: an aircraft's details beside the radar, not over it,
                // so the radar keeps moving next to them (#39).
                if isPad, let hex = viewModel.selectedHex {
                    HStack {
                        Spacer()
                        VStack(spacing: 0) {
                            HStack {
                                Spacer()
                                Button { viewModel.selectedHex = nil } label: {
                                    Image(systemName: "xmark.circle.fill").font(.title2)
                                        .foregroundStyle(.white, .gray.opacity(0.4))
                                }
                                .accessibilityLabel("Close details")
                            }
                            .padding([.top, .horizontal], 12)
                            AircraftDetailView(viewModel: viewModel, location: location, hex: hex,
                                               findInSky: { findInSky(hex) }, inPanel: true)
                        }
                        .frame(width: panelW)
                        .background(Color(.systemBackground).opacity(0.96))
                        .clipShape(RoundedRectangle(cornerRadius: 18, style: .continuous))
                        .padding(.top, 64)          // below the controls, which stay usable
                        .padding([.horizontal, .bottom], 16)
                        .environment(\.colorScheme, pal.dark ? .dark : .light)
                    }
                    .transition(.move(edge: .trailing).combined(with: .opacity))
                }
            }
        }
        .background(pal.bg)
        // sheets, settings and the details panel follow the theme
        .preferredColorScheme(pal.dark ? .dark : .light)
        .statusBarHidden(true)
        .overlay(alignment: .bottomTrailing) {
            // not over the iPad's details panel, which reaches that corner
            if !showWelcome && !(isPad && viewModel.selectedHex != nil) { mapCredit.keepsTagsOut() }
        }
        .onPreferenceChange(KeepOutKey.self) { rects in keepOut = rects }
        .task(id: arrowNote) {
            guard arrowNote != nil else { return }
            try? await Task.sleep(for: .seconds(2))
            withAnimation { arrowNote = nil }
        }
        .sheet(isPresented: $showCredits) {
            NavigationStack {
                CreditsView()
                    .toolbar { ToolbarItem(placement: .confirmationAction) { Button("Done") { showCredits = false } } }
            }
            .preferredColorScheme(pal.dark ? .dark : .light)
        }
        .overlay {
            if showWelcome {
                WelcomeView(pal: pal, ui: ui,
                            live: { finishWelcome(); location.start() },
                            demo: { finishWelcome(); viewModel.setDemo(true) },
                            haveRadar: { finishWelcome(); showSettings = true })
                .transition(.opacity)
            }
        }
        .onAppear {
            syncHasRadar()
            // Only on a first launch with nothing set up and iOS not yet
            // asked: anyone who has answered the location prompt has met the
            // app already.
            if !welcomed {
                if !viewModel.hasRadar && !viewModel.isDemo && location.undecided { showWelcome = true }
                else { welcomed = true }
            }
            viewModel.start()
            if viewModel.wantsLocation && !showWelcome { location.start() }
        }
        .onChange(of: pairing.radars.count) { _, _ in syncHasRadar() }
        // The network's view of the sky around you needs the phone's location.
        .onChange(of: viewModel.wantsLocation) { _, wants in if wants && !showWelcome { location.start() } }
        // "I have a radar" from the welcome, and Settings closed unpaired:
        // the sky around the phone, which needs its location
        .onChange(of: showSettings) { _, open in if !open && viewModel.wantsLocation && !showWelcome { location.start() } }
        .onChange(of: viewModel.centreOnMe) { _, on in if on { location.start() } }
        // back from the background: say "connecting" until the radar answers
        .onChange(of: scenePhase) { _, phase in
            if phase == .active { syncHasRadar(); viewModel.resume(); if inWallMode { wallHintTick += 1 } }
            // a follow outlives iOS ending the app in the background (#147)
            if phase == .background { viewModel.keepFollow() }
        }
        .onReceive(location.$coordinate) { viewModel.me = $0 }
        // An alert was tapped (#61): its aircraft's details, and the view on it.
        .onReceive(PushManager.shared.$openHex) { hex in
            guard let hex else { return }
            PushManager.shared.openHex = nil
            showSky = false; showLogbook = false; showSettings = false
            if viewModel.plane(hex) != nil {
                viewModel.followHex = hex
                if viewModel.rangeNm > 5 { viewModel.setRange(5) }
            }
            viewModel.selectedHex = hex
        }
        .onDisappear { viewModel.stop() }
        .animation(.easeOut(duration: 0.2), value: viewModel.selectedHex)
        .onAppear {
            if wallMode && !canWallMode { wallMode = false }   // a phone left in wall mode by an older build
            UIApplication.shared.isIdleTimerDisabled = inWallMode
        }
        .onChange(of: wallMode) { _, on in
            UIApplication.shared.isIdleTimerDisabled = on && canWallMode
            if on { wallHintTick += 1 }
        }
        // In wall mode any tap also names the way out again; it doesn't
        // take the tap from the radar (an aircraft still opens).
        .simultaneousGesture(TapGesture().onEnded { wallHintTick += 1 },
                             including: inWallMode ? .all : .subviews)
        .task(id: wallHintTick) {
            // tick 0 runs at launch: an app that opens in wall mode says so
            guard inWallMode else { wallHintShown = false; return }
            withAnimation { wallHintShown = true }
            try? await Task.sleep(for: .seconds(8))
            if !Task.isCancelled { withAnimation { wallHintShown = false } }
        }
        .task(id: wallMode) {
            while inWallMode && !Task.isCancelled {
                checkNight()
                try? await Task.sleep(for: .seconds(60))
            }
        }
        .sheet(item: Binding(
            // the iPad shows details in its side panel instead
            // (and not under Sky view: folding there waits till it closes)
            get: { isPad || showSky ? nil : viewModel.selectedHex.map(SelectedAircraft.init) },
            set: { sel in
                // Closed because the iPhone Duo unfolded: the same aircraft
                // stays selected and its details move to the side panel (#101).
                if sel == nil && (viewModel.detailsInPanel || showSky) { return }
                viewModel.selectedHex = sel?.id
            })) { sel in
            AircraftDetailView(viewModel: viewModel, location: location, hex: sel.id,
                               findInSky: { findInSky(sel.id) }, inPanel: false)
                .presentationDetents([.medium, .large])
                .preferredColorScheme(pal.dark ? .dark : .light)
        }
        .sheet(isPresented: $showLogbook) {
            // the demo has a logbook of its own, radar or no radar
            LogbookView(noRadar: !viewModel.hasRadar && !viewModel.isDemo, tryDemo: { viewModel.setDemo(true) })
                .preferredColorScheme(pal.dark ? .dark : .light)
        }
        .fullScreenCover(isPresented: $showSky) {
            SkyView(viewModel: viewModel, location: location, focus: skyFocus, backToRadar: { hex in
                showSky = false
                // after the cover has gone, so the details can open over the radar
                DispatchQueue.main.asyncAfter(deadline: .now() + 0.45) { viewModel.selectedHex = hex }
            })
        }
        .sheet(isPresented: $showInvite) {
            RadarInviteSheet(viewModel: viewModel, pair: {
                showInvite = false
                // after this sheet has gone: one presentation at a time
                DispatchQueue.main.asyncAfter(deadline: .now() + 0.45) { showSettings = true }
            })
            .preferredColorScheme(pal.dark ? .dark : .light)
        }
        // an address typed or cleared in Settings is a radar gained or lost
        .sheet(isPresented: $showSettings, onDismiss: syncHasRadar) {
            SettingsView(viewModel: viewModel).environmentObject(pairing).environmentObject(PushManager.shared)
                .environmentObject(setup)
        }
        .confirmationDialog("Pair with this radar?", isPresented: Binding(
            get: { pairing.pendingLink != nil },
            set: { if !$0 { pairing.pendingLink = nil } }), titleVisibility: .visible) {
            Button("Pair") { pairing.confirmPending() }
            Button("Cancel", role: .cancel) { pairing.pendingLink = nil }
        } message: {
            Text(pairingMessage)
        }
        // A new radar's setup link, opened from outside the app (2.18): it
        // joins a WiFi network, sends it the home WiFi password and pairs
        // this phone with the radar, so it needs a yes first, the same as
        // pairing. Only a link naming a certificate gets this far
        // (RadarSetup.handle, 2026-11-15). The certificate keeps the setup
        // private to whatever holds it; it doesn't say whose radar that is.
        .confirmationDialog("Set up a new radar?", isPresented: Binding(
            get: { setup.pendingLink != nil },
            set: { if !$0 { setup.pendingLink = nil } }), titleVisibility: .visible) {
            Button("Set up") { setup.confirmPending() }
            Button("Cancel", role: .cancel) { setup.pendingLink = nil }
        } message: {
            Text(setupMessage)
        }
        // A code scanned in the app that names no certificate (a radar made
        // before certificates): asked once before anything is sent
        // (2026-11-15).
        .confirmationDialog("This radar has no certificate", isPresented: Binding(
            get: { setup.unprotectedLink != nil },
            set: { if !$0 { setup.unprotectedLink = nil } }), titleVisibility: .visible) {
            Button("Continue") { setup.confirmUnprotected() }
            Button("Cancel", role: .cancel) { setup.unprotectedLink = nil }
        } message: {
            Text(RadarSetup.unprotectedQuestion(onSetupNetwork: setup.unprotectedLink?.onSetupNetwork ?? true))
        }
        .alert(pairing.message ?? "", isPresented: Binding(
            get: { pairing.message != nil && !showSettings },
            set: { if !$0 { pairing.message = nil } })) {
            Button("OK", role: .cancel) { pairing.message = nil }
        }
    }

    // The two dialogs' messages, built step by step: as one expression they
    // took GitHub's Swift compiler past its type-checking limit (CodeQL).
    // Pairing's says what the radar gets, and whether the radar view moves
    // to it (2026-10-26): a link can come from any page or message.
    private var pairingMessage: String {
        guard let link = pairing.pendingLink else { return "" }
        var text = "Only pair with a code shown on your own radar's screen. This phone will get that radar's alerts."
        // What the radar is told of this phone's location, as it will be
        // (2026-11-15): a radar new to this phone by a link starts without it,
        // and one already paired keeps the owner's choice.
        if let known = pairing.radars.first(where: { $0.unit == link.unit }) {
            text += known.shareLocation == false
                ? " It stays as you set it: not told where this phone is."
                : " As now, while Approaching me, or nearby alerts about where you are, is on, that radar gets this phone's location."
        } else {
            text += " It won't get this phone's location unless you turn that on afterwards, on its page under Settings › Paired radars; Approaching me and nearby alerts about where you are need it."
        }
        if let name = link.name {
            text += "\nIt calls itself “\(name)”."
            if pairing.radars.contains(where: { $0.name == name && $0.unit != link.unit }) {
                text += " You already have a radar by that name: this is a different one."
            }
        }
        if let host = link.host { text += "\nRadar at \(host)" }
        if link.host != nil || link.publicURL != nil {
            text += PairingStore.radarViewUnset ? "\nThe radar view will read it." : "\nThe radar view stays on the radar it reads now."
        }
        return text
    }

    // Says only what the app knows (2026-11-15): the link names the radar,
    // and nothing in it shows whose radar that is.
    private var setupMessage: String {
        var text = "The link names the radar; the app can't tell whose it is. Continue only if you just scanned the code on your own new radar's screen. "
        if let ssid = setup.pendingLink?.ssid {
            text += "Your phone will join its setup network “\(ssid)” and send it your home WiFi password. "
        } else if let lan = setup.pendingLink?.lan {
            text += "It will set up the radar at \(lan) on this network. "
        }
        // what else a yes does (SR-06, 2026-11-15)
        text += "This phone will pair with that radar and get its alerts. "
        text += "The radar gets this phone's location only if you choose that."
        return text
    }

    /// A radar is paired, or one was typed in by address.
    private func syncHasRadar() {
        viewModel.hasRadar = !pairing.radars.isEmpty || APIConfig.baseURL != APIConfig.defaultBaseURL
        // another radar's addresses, or none: the last one's place isn't this one's
        let reads = APIConfig.baseURL + "|" + (APIConfig.awayURL ?? "") + "|" + (viewModel.hasRadar ? "1" : "0")
        if let was = radarRead, was != reads {
            viewModel.radarChanged()
            WatchSync.shared.push()
            WidgetCenter.shared.reloadAllTimelines()
        }
        radarRead = reads
        // for the widgets, which can't see the pairing: "no radar yet" is
        // not "your radar can't be reached"
        if APIConfig.hasRadar != viewModel.hasRadar {
            APIConfig.hasRadar = viewModel.hasRadar
            WidgetCenter.shared.reloadAllTimelines()
            WatchSync.shared.push()
        }
    }

    /// The map's credit (#120), where MapLibre's ⓘ was: OpenStreetMap's
    /// license asks for it to be seen, and the weather layers' terms for
    /// theirs while they show. A tap opens the full credits.
    private var mapCredit: some View {
        // one source to a line, so none is ever cut short
        var lines = ["MAP © OPENSTREETMAP · OPENMAPTILES · OPENFREEMAP"]
        if showStorms {
            // whichever source draws is credited: NOAA's, or IEM's while it
            // stands in for NOAA
            switch WeatherRadar.Source(rawValue: weatherSource) {
            case .outside: break
            case .iem: lines.append("RADAR: IOWA ENVIRONMENTAL MESONET (NWS NEXRAD)")
            default: lines.append("RADAR: NOAA NATIONAL WEATHER SERVICE")
            }
        }
        return Button { showCredits = true } label: {
            VStack(alignment: .trailing, spacing: 1) {
                ForEach(lines, id: \.self) { Text($0).fixedSize() }
            }
            .font(.system(size: 8 * ui, weight: .medium, design: .monospaced))
            .tracking(0.5)
            .foregroundColor(pal.text.opacity(inWallMode ? 0.45 : 0.7))
            .shadow(color: pal.bg.opacity(0.9), radius: 2)
            .padding(.horizontal, 10).padding(.vertical, 8)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityLabel("Map credits")
        .padding(.trailing, 6).padding(.bottom, 2)
    }

    private func finishWelcome() {
        welcomed = true
        withAnimation(.easeOut(duration: 0.2)) { showWelcome = false }
    }

    /// Without a radar, on the sky around the phone, until its owner puts it
    /// away: the way to what a radar adds. Not over the demo, wall mode, or
    /// the words about location being off.
    private var wantsInvite: Bool {
        !viewModel.hasRadar && !viewModel.isDemo && !inviteDismissed && !inWallMode
            && viewModel.networkOn && viewModel.hasViewCentre && !viewModel.networkFailing
    }

    private var invitePill: some View {
        HStack(spacing: 0) {
            Button { showInvite = true } label: {
                Label("See what a StratoScan radar adds", systemImage: "antenna.radiowaves.left.and.right")
                    .font(.system(size: 13 * ui, weight: .semibold))
                    .lineLimit(1).minimumScaleFactor(0.8)
                    .padding(.leading, 14).padding(.vertical, 10)
            }
            Button { withAnimation { inviteDismissed = true } } label: {
                Image(systemName: "xmark").font(.system(size: 11 * ui, weight: .bold))
                    .frame(minWidth: 44, minHeight: 44)
                    .contentShape(Rectangle())
                    .foregroundColor(pal.textDim)
            }
            .accessibilityLabel("Don't show this again")
        }
        .buttonStyle(.plain)
        .foregroundColor(pal.mid)
        .background(pal.bg.opacity(0.9), in: Capsule())
        .overlay(Capsule().stroke(pal.mid.opacity(0.5), lineWidth: 1))
        .padding(.horizontal, 16).padding(.bottom, 8)
    }

    /// Between sunset and sunrise at the radar (Sun), checked once a minute
    /// while in wall mode.
    @State private var nightNow = false
    private func checkNight() {
        guard let h = viewModel.home else { nightNow = false; return }
        nightNow = Sun.isNight(lat: h.lat, lon: h.lon)
    }

    /// From an aircraft's details to Sky view, looking for it.
    private func findInSky(_ hex: String) {
        skyFocus = hex
        viewModel.selectedHex = nil
        // after the details sheet has gone: one presentation at a time
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.45) { showSky = true }
    }

    /// The logo sits centered between the top bar's two groups of buttons. On
    /// an iPhone the left group (labels, location, Sky view: three buttons on
    /// discs, 44 pt each) reached into it (2026-10-13: "the binoculars
    /// overlaps the StratoScan icon"). So it is sized to the gap that is left
    /// on both sides of the center, and on a phone so narrow that it would be
    /// too small to read, it moves below the buttons instead.
    /// The gap between the top bar's buttons.
    static let barSpacing: CGFloat = 8

    private func logoLayout(_ width: CGFloat) -> (height: CGFloat, below: Bool) {
        let full = 32 * ui
        if inWallMode { return (full, false) }        // no buttons up there
        // the wider group: three discs and the two gaps between them (the
        // gaps were left out, and the binoculars covered the logo's edge)
        let group: CGFloat = 3 * 44 + 2 * Self.barSpacing
        let gap = width - 2 * (group + 8)              // centered: clear of it on both sides
        let fit = gap / StratoScanLogo.widthPerHeight
        if fit >= full { return (full, false) }
        if fit >= 22 { return (fit, false) }        // the wordmark still about 9 pt high
        return (full, true)
    }

    private func hud(_ width: CGFloat) -> some View {
        let logo = logoLayout(width)
        return VStack(spacing: 2) {
            StratoScanLogo(height: logo.height, onLight: !pal.dark)
                .opacity(0.9)
                .padding(.top, logo.below ? 44 : 0)
                .padding(.bottom, 6)
            if viewModel.isZoomed {
                // A real button: it was small text, easy to miss and to miss tapping.
                Button { viewModel.resetView() } label: {
                    Label(viewModel.awayFromRadar && viewModel.hasRadar ? "BACK TO THE RADAR" : "RESET VIEW",
                          systemImage: "arrow.counterclockwise")
                        .font(.system(size: 13 * ui, weight: .semibold, design: .monospaced))
                        .tracking(1)
                        .padding(.horizontal, 16 * ui)
                        .padding(.vertical, 9 * ui)
                        .foregroundColor(pal.mid)
                        // solid enough to read over the map and its tags (#121)
                        .background(pal.mid.opacity(0.16), in: Capsule())
                        .background(pal.bg.opacity(0.88), in: Capsule())
                        .overlay(Capsule().stroke(pal.mid.opacity(0.55), lineWidth: 1))
                        .contentShape(Capsule())
                }
                .buttonStyle(.plain)
                .padding(.bottom, 8)
            }
            Text(locationText)
                .font(.system(size: 10 * ui, design: .monospaced))
                .tracking(1.5)
                .foregroundColor(pal.text.opacity(0.85))
                .shadow(color: pal.bg.opacity(0.9), radius: 2)
                .textCase(.uppercase)
                .multilineTextAlignment(.center)
            Text(countText)
                .font(.system(size: 15 * ui, design: .monospaced))
                .tracking(1)
                .foregroundColor(pal.text)
                .shadow(color: pal.bg.opacity(0.9), radius: 2)
            if let arrowNote {
                Text(arrowNote)
                    .font(.system(size: 11 * ui, weight: .semibold, design: .monospaced))
                    .tracking(1.5)
                    .foregroundColor(Color(hex: "#3b82f6"))
                    .padding(.horizontal, 12).padding(.vertical, 5)
                    .background(pal.bg.opacity(0.88), in: Capsule())
                    .padding(.top, 4)
                    .transition(.opacity)
            }
            // At home, while the radar's own check finds its public web
            // address down (#82): said before the owner leaves and needs it.
            if !pairing.publicAddressDown.isEmpty, viewModel.connected, Endpoint.shared.whereNow == .home {
                Text("PUBLIC ADDRESS DOWN · REPAIRING")
                    .font(.system(size: 10 * ui, weight: .semibold, design: .monospaced))
                    .tracking(1.2)
                    .foregroundColor(.orange)
                    .shadow(color: pal.bg.opacity(0.9), radius: 2)
                    .padding(.top, 2)
                    .accessibilityLabel("Your radar's public web address is down. The radar is repairing it; away from home it can't be reached until then.")
            }
        }
        .padding(.horizontal, 12)
    }

    private var countText: String {
        // With the radar out of reach long enough for its own to be gone,
        // what is there is the network's, heard by the radar or not.
        let radarGone = !viewModel.connected && viewModel.networkOn && viewModel.planes.isEmpty
        if viewModel.beyondRadar || !viewModel.hasRadar || radarGone {
            let n = viewModel.networkCount + viewModel.allPlanes.filter { !$0.fromView && viewModel.distanceFromCentre($0) <= viewModel.rangeNm }.count
            return "\(n) AIRCRAFT"
        }
        return viewModel.notHeardCount > 0
            ? "\(viewModel.aircraftCount) AIRCRAFT · \(viewModel.notHeardCount) NOT HEARD"
            : "\(viewModel.aircraftCount) AIRCRAFT"
    }

    private var rangeText: String {
        viewModel.rangeNm >= 5 ? String(format: "%.0fNM", viewModel.rangeNm) : String(format: "%.1fNM", viewModel.rangeNm)
    }

    /// Where the view is, and what it is looking at.
    private var locationText: String {
        // Missing, it is looked for where it should be by now, and the line
        // says the place is an estimate (#147, 2026-12-17).
        if viewModel.followHex != nil, viewModel.followSearching {
            return "LOOKING FOR \(viewModel.followName) · ESTIMATED · \(rangeText)"
        }
        if let h = viewModel.followHex, let p = viewModel.plane(h) {
            return "FOLLOWING \(p.cs) · \(rangeText)"
        }
        if location.denied && viewModel.centreOnMe { return "LOCATION IS OFF FOR STRATOSCAN IN SETTINGS" }
        let points = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"]
        func fromRadar(_ br: Geo.BearingRange, _ who: String) -> String {
            let dir = points[Int((br.bearing / 45).rounded()) % 8]
            return br.range < 10 ? String(format: "%@ · %.1f NM %@ OF YOUR RADAR", who, br.range, dir)
                                 : String(format: "%@ · %.0f NM %@ OF YOUR RADAR", who, br.range, dir)
        }
        if viewModel.centreOnMe, viewModel.me != nil {
            if let br = viewModel.meFromRadar, viewModel.hasRadar { return fromRadar(br, "YOU") + " · " + rangeText }
            return "AROUND YOU · " + rangeText
        }
        if viewModel.panCentre != nil, let br = viewModel.viewFromRadar, viewModel.hasRadar, br.range > 1 {
            return fromRadar(br, "LOOKING") + " · " + rangeText
        }
        func place(_ c: Coordinate) -> String {
            String(format: "%.4f°%@ %.4f°%@ · ", abs(c.lat), c.lat >= 0 ? "N" : "S", abs(c.lon), c.lon >= 0 ? "E" : "W") + rangeText
        }
        if !viewModel.hasRadar && !viewModel.isDemo {
            // Without a radar the view rests on the phone. It said "FINDING
            // YOU…" for as long as the center-on-me button was untouched,
            // with the map already on the phone (2026-11-15).
            if let moved = viewModel.panCentre { return place(moved) }
            if viewModel.me != nil { return "AROUND YOU · " + rangeText }
            return location.denied ? "LOCATION IS OFF FOR STRATOSCAN IN SETTINGS" : "FINDING YOU…"
        }
        guard let home = viewModel.home else { return "LOCATING…" }
        return place(home)
    }

    /// The network's data and its license, for the line at the bottom.
    private var networkCredit: String {
        let c = NetworkCredit.current
        return "DATA: \(c.name.uppercased()) (\(c.license))"
    }

    /// The service said to come back later: what is there stays until it is
    /// too old, and the next answer takes this away (2026-12-11).
    @ViewBuilder private var networkBusyNote: some View {
        if viewModel.networkBusy {
            Text("The public network is busy.")
                .font(.system(size: 13 * ui)).foregroundColor(pal.text).shadow(color: pal.bg, radius: 2)
        }
    }

    /// The line at the bottom: where the aircraft are coming from, or what
    /// is needed for there to be any.
    @ViewBuilder
    private func footer(_ geo: GeometryProxy) -> some View {
        let mono = Font.system(size: 10 * ui, weight: .medium, design: .monospaced)
        let pad = geo.size.height * 0.06
        if viewModel.isDemo {
            Text("DEMO · TRAFFIC RECORDED NEAR RDU").font(mono).tracking(2).foregroundColor(pal.textDim).padding(.bottom, pad)
        } else if viewModel.networkOn && !viewModel.hasViewCentre && (!viewModel.hasRadar || (!viewModel.connecting && !viewModel.connected)) {
            // Without a radar (or with one that can't be reached and whose
            // place was never read) the view is the sky around the phone, and
            // this is before the phone's location: asked for and not here yet,
            // or refused. Refused, the screen was an empty sea with no word of
            // why (2026-11-15).
            if location.denied {
                VStack(spacing: 8) {
                    Text("LOCATION IS OFF FOR STRATOSCAN").font(mono).tracking(2).foregroundColor(pal.bad)
                    Text("The aircraft around you are found from where you are.")
                        .font(.system(size: 11 * ui)).foregroundColor(pal.textDim).multilineTextAlignment(.center)
                    Button("Turn it on in Settings") {
                        if let url = URL(string: UIApplication.openSettingsURLString) { UIApplication.shared.open(url) }
                    }
                    .font(.system(size: 13 * ui, weight: .medium)).foregroundColor(pal.mid)
                    Button("Or try the demo") { viewModel.setDemo(true) }
                        .font(.system(size: 13 * ui, weight: .medium)).foregroundColor(pal.mid)
                }
                .padding(.horizontal, 24).padding(.bottom, pad)
            } else {
                VStack(spacing: 8) {
                    HStack(spacing: 8) {
                        ProgressView().controlSize(.small).tint(pal.textDim)
                        Text("FINDING YOU…").font(mono).tracking(2).foregroundColor(pal.textDim)
                    }
                    // a way on if the phone is never found (indoors, a simulator)
                    if !viewModel.hasRadar {
                        Button("Or try the demo") { viewModel.setDemo(true) }
                            .font(.system(size: 13 * ui, weight: .medium)).foregroundColor(pal.mid)
                    }
                }
                .padding(.bottom, pad)
            }
        } else if viewModel.connecting {
            HStack(spacing: 8) {
                ProgressView().controlSize(.small).tint(pal.textDim)
                Text(viewModel.hasRadar ? "CONNECTING TO YOUR RADAR…" : "FINDING AIRCRAFT AROUND YOU…")
                    .font(mono).tracking(2).foregroundColor(pal.textDim)
            }
            .padding(.bottom, pad)
        } else if viewModel.networkOn && (viewModel.beyondRadar || !viewModel.hasRadar || !viewModel.connected) && location.denied && viewModel.centreOnMe {
            // around me needs the phone's location
            VStack(spacing: 8) {
                Text("LOCATION IS OFF FOR STRATOSCAN").font(mono).tracking(2).foregroundColor(pal.bad)
                Button("Turn it on in Settings") {
                    if let url = URL(string: UIApplication.openSettingsURLString) { UIApplication.shared.open(url) }
                }
                .font(.system(size: 13 * ui, weight: .medium)).foregroundColor(pal.mid)
            }
            .padding(.bottom, pad)
        } else if viewModel.source == .network && viewModel.networkFailing && viewModel.networkCount == 0 {
            // Offline, or the service down: an empty map said nothing
            // (#119). Without a radar, the demo is the way on.
            VStack(spacing: 8) {
                Text("THE PUBLIC NETWORK ISN'T ANSWERING").font(mono).tracking(2).foregroundColor(pal.bad)
                    .shadow(color: pal.bg, radius: 2)
                Text("This phone may be offline. StratoScan keeps trying.")
                    .font(.system(size: 13 * ui)).foregroundColor(pal.text).multilineTextAlignment(.center)
                    .shadow(color: pal.bg, radius: 2)
                if !viewModel.hasRadar {
                    Button("Or try the demo") { viewModel.setDemo(true) }
                        .font(.system(size: 13 * ui, weight: .medium)).foregroundColor(pal.mid)
                }
            }
            .padding(.horizontal, 24).padding(.bottom, pad)
        } else if viewModel.source == .network {
            // the network's data, and its license's credit
            // Said first, and in a word: whose aircraft these are. Without a
            // radar they are the public network's, around the phone or
            // wherever the map was moved to.
            let why = !viewModel.hasRadar ? (viewModel.panCentre == nil ? "PUBLIC NETWORK · AROUND YOU" : "PUBLIC NETWORK")
                : (!viewModel.connected && !viewModel.beyondRadar ? "YOUR RADAR IS OUT OF REACH" : "BEYOND YOUR RADAR")
            let covered = NetworkFeed.discs(around: viewModel.viewCentre, halfNm: viewModel.rangeNm).coveredNm
            let reach = covered < viewModel.rangeNm ? " · WITHIN \(Int(covered)) NM OF THE MIDDLE" : ""
            // read as easily as the header's lines: in the dim color it
            // was lost on a dark map
            VStack(spacing: 4) {
                Text("\(why) · \(networkCredit)\(reach)")
                    .font(mono).tracking(2).foregroundColor(pal.text.opacity(0.85)).shadow(color: pal.bg.opacity(0.9), radius: 2)
                    .multilineTextAlignment(.center)
                networkBusyNote
            }
            .padding(.horizontal, 24).padding(.bottom, pad)
        } else if viewModel.viaAway && !viewModel.isStale {
            // the radar's own aircraft, and the network's, which the app
            // asks for itself here (2026-12-11)
            VStack(spacing: 4) {
                Text("AWAY · VIA THE RADAR'S PUBLIC PAGE" + (viewModel.networkCount > 0 ? " · \(networkCredit)" : ""))
                    .font(mono).tracking(2).foregroundColor(pal.textDim).multilineTextAlignment(.center)
                networkBusyNote
            }
            .padding(.horizontal, 24).padding(.bottom, pad)
        } else if viewModel.hasRadar && viewModel.beyondRadar && !viewModel.networkOn {
            Text("NO RADAR DATA HERE · THE PUBLIC NETWORK IS OFF IN SETTINGS")
                .font(mono).tracking(2).foregroundColor(pal.textDim).multilineTextAlignment(.center)
                .padding(.horizontal, 24).padding(.bottom, pad)
        } else if viewModel.isStale {
            VStack(spacing: 10) {
                Text(viewModel.hasRadar ? "NO SIGNAL — CHECK RECEIVER" : "NO RADAR").font(mono).tracking(2).foregroundColor(pal.bad)
                if pairing.radars.isEmpty {
                    // No radar (#41): the sky around you, or the demo.
                    VStack(spacing: 10) {
                        Text("No StratoScan radar yet?").font(.system(size: 14 * ui, weight: .semibold)).foregroundColor(pal.text)
                        Button {
                            location.start()
                            viewModel.showAroundMe()
                        } label: {
                            Label("See aircraft around you", systemImage: "location.viewfinder")
                                .font(.system(size: 14 * ui, weight: .semibold))
                                .padding(.horizontal, 16).padding(.vertical, 9)
                                .foregroundColor(pal.mid)
                                .background(pal.mid.opacity(0.14), in: Capsule())
                                .overlay(Capsule().stroke(pal.mid.opacity(0.5), lineWidth: 1))
                        }
                        .buttonStyle(.plain)
                        Text("Live, from \(NetworkCredit.current.name). To find them, the app asks StratoScan's service about an area within about 30 miles of you.")
                            .font(.system(size: 11 * ui)).foregroundColor(pal.textDim)
                            .multilineTextAlignment(.center).frame(maxWidth: 300 * ui)
                        Button("Or try the demo") { viewModel.setDemo(true) }
                            .font(.system(size: 13 * ui, weight: .medium))
                            .foregroundColor(pal.mid)
                    }
                }
            }
            .padding(.bottom, pad)
        } else if viewModel.source == .radar && !inWallMode {
            // and with one, at home, they are its own: nothing said so
            // "live" only while its receiver is writing its list: the radar's
            // web side answers with the receiver stopped too
            Text(viewModel.receiverReporting ? "YOUR RADAR · LIVE" : "YOUR RADAR · ITS RECEIVER HAS STOPPED REPORTING")
                .font(mono).tracking(2)
                .foregroundColor(viewModel.receiverReporting ? pal.text.opacity(0.85) : pal.bad)
                .shadow(color: pal.bg.opacity(0.9), radius: 2)
                .multilineTextAlignment(.center).padding(.horizontal, 24).padding(.bottom, pad)
        }
    }
}

private struct SelectedAircraft: Identifiable { let id: String }

/// The first launch without a radar (#119): what the app shows, and what
/// asking for location means, before iOS asks. Live aircraft first, since
/// real planes overhead are the point; the demo for anyone who would
/// rather not share a location, or is somewhere without aircraft.
private struct WelcomeView: View {
    let pal: Palette
    let ui: CGFloat
    let live: () -> Void
    let demo: () -> Void
    let haveRadar: () -> Void

    var body: some View {
        ZStack {
            pal.bg.ignoresSafeArea()
            ScrollView {
                VStack(spacing: 22) {
                    Image(systemName: "dot.radiowaves.left.and.right")
                        .font(.system(size: 54 * ui, weight: .light))
                        .foregroundColor(pal.mid)
                        .accessibilityHidden(true)
                    Text("The aircraft flying around you")
                        .font(.system(size: 28 * ui, weight: .bold))
                        .foregroundColor(pal.text)
                        .multilineTextAlignment(.center)
                    Text("StratoScan shows the aircraft overhead on a radar, with where each one is going and how high it is.")
                        .font(.system(size: 18 * ui))
                        .foregroundColor(pal.text.opacity(0.85))
                        .multilineTextAlignment(.center)
                    VStack(spacing: 10) {
                        Button(action: live) {
                            Label("See live aircraft around you", systemImage: "location.fill")
                                .font(.system(size: 19 * ui, weight: .semibold))
                                .frame(maxWidth: .infinity, minHeight: 52 * ui)
                                .foregroundColor(pal.bg)
                                .background(pal.mid, in: RoundedRectangle(cornerRadius: 14, style: .continuous))
                        }
                        .buttonStyle(.plain)
                        Text("iOS will ask to use your location. To find the aircraft near you, the app asks StratoScan's service about an area within about 30 miles of you. You can turn this off in Settings.")
                            .font(.system(size: 15 * ui))
                            .foregroundColor(pal.textDim)
                            .multilineTextAlignment(.center)
                    }
                    Button(action: demo) {
                        Text("Try the demo")
                            .font(.system(size: 19 * ui, weight: .semibold))
                            .frame(maxWidth: .infinity, minHeight: 52 * ui)
                            .foregroundColor(pal.mid)
                            .overlay(RoundedRectangle(cornerRadius: 14, style: .continuous).stroke(pal.mid, lineWidth: 1.5))
                    }
                    .buttonStyle(.plain)
                    Text("Recorded traffic near Raleigh-Durham. No location needed.")
                        .font(.system(size: 15 * ui))
                        .foregroundColor(pal.textDim)
                        .multilineTextAlignment(.center)
                    Button("I have a StratoScan radar", action: haveRadar)
                        .font(.system(size: 17 * ui, weight: .medium))
                        .foregroundColor(pal.mid)
                        .frame(minHeight: 44)
                        .padding(.top, 6)
                }
                .padding(.horizontal, 28)
                .padding(.vertical, 40)
                .frame(maxWidth: 520 * ui)
                .frame(maxWidth: .infinity)
            }
        }
    }
}

#Preview {
    ContentView().environmentObject(PairingStore()).environmentObject(RadarSetup())
}


/// A control on the map's top bar. It used to be the theme's dim text color
/// straight on the map, and on a gray map (the Classic theme over the map's
/// own color filter) the icons and the location line vanished altogether
/// (2026-10-12: "the buttons across the top are gone"). A disc of the theme's
/// background behind each one, and the theme's full text color, keep them
/// visible on any map in any theme.
private struct TopBarIcon: ViewModifier {
    let pal: Palette
    let tint: Color?
    func body(content: Content) -> some View {
        content
            .foregroundColor(tint ?? pal.text)
            .frame(width: 38, height: 38)
            .background(Circle().fill(pal.bg.opacity(0.72)))
            .overlay(Circle().stroke(pal.textDim.opacity(0.35), lineWidth: 0.5))
            .padding(3)
    }
}

extension View {
    func topBarIcon(_ pal: Palette, tint: Color? = nil) -> some View {
        modifier(TopBarIcon(pal: pal, tint: tint)).keepsTagsOut()
    }
}

/// The places on the screen, in global coordinates, that aircraft tags
/// keep out of (#121): RadarView turns them into its own.
struct KeepOutKey: PreferenceKey {
    static var defaultValue: [CGRect] = []
    static func reduce(value: inout [CGRect], nextValue: () -> [CGRect]) { value += nextValue() }
}

extension View {
    /// Tags keep clear of this view.
    func keepsTagsOut() -> some View {
        background(GeometryReader { g in
            Color.clear.preference(key: KeepOutKey.self, value: g.size == .zero ? [] : [g.frame(in: .global)])
        })
    }
}

/// Keeps a screen's top controls off its rounded corners (#101). Where
/// something already sits across the top (an iPhone's Dynamic Island or
/// notch, upright), the safe area puts the controls below it, well clear of
/// the corners. Where nothing does, the safe area reaches the very top and
/// sides: the iPhone Duo unfolded, with the status bar hidden, put the
/// outermost buttons right into its large rounded corners, half out of
/// sight (2026-11-14). There they come in from the top and the sides.
struct ClearOfScreenCorners: ViewModifier {
    /// Less than this across the top: nothing there, the corners are bare.
    static let bare: CGFloat = 20
    static let top: CGFloat = 12
    static let side: CGFloat = 22
    /// What the controls need beyond the safe area, given its insets.
    static func extra(_ i: EdgeInsets) -> EdgeInsets {
        guard i.top < bare else { return EdgeInsets() }
        return EdgeInsets(top: max(0, top - i.top), leading: max(0, side - i.leading),
                          bottom: 0, trailing: max(0, side - i.trailing))
    }
    func body(content: Content) -> some View {
        // Inside the safe area, the reader is told the screen's insets
        // (ignoring the safe area would tell it none), and the controls only
        // need what the safe area doesn't already give.
        GeometryReader { g in
            content.padding(Self.extra(g.safeAreaInsets))
                // a reader puts what it holds at its top left: the logo,
                // narrower than the screen, stays centered
                .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .top)
        }
    }
}

extension View {
    func clearOfScreenCorners() -> some View { modifier(ClearOfScreenCorners()) }
}
