import SwiftUI
import WidgetKit

struct ContentView: View {
    @Environment(\.scenePhase) private var scenePhase
    @StateObject private var viewModel = RadarViewModel()
    @StateObject private var location = PhoneLocation()
    @StateObject private var santa = SantaRide()
    @State private var showSky = false
    /// The aircraft Sky view was opened to find, if any.
    @State private var skyFocus: String?
    @State private var showLogbook = false
    @State private var showSettings = false
    @State private var showInvite = false
    /// "My flights and aircraft" (#161).
    @State private var showWatches = false
    /// It is up, or still sliding away; and "Add a flight" was tapped on the
    /// welcome or the map (#242). WatchesHost sees to both.
    @State private var watchesUp = false
    @State private var addFlight = false
    @EnvironmentObject private var watches: WatchList
    /// What the person uses the app for (#242), as stored: nothing until said.
    @AppStorage(Use.key) private var storedUse: String?
    private var use: Use? { Use.read(storedUse) }
    /// The "Add a flight" pill, put away by its owner.
    @AppStorage("stratoscan.addPillDismissed") private var addPillDismissed = false
    /// The addresses the radar view last read, to notice when they change.
    @State private var radarRead: String?
    /// The invitation on the radar screen, put away by its owner. What a
    /// radar adds stays in Settings and behind the logbook's button.
    @AppStorage("stratoscan.inviteDismissed") private var inviteDismissed = false
    /// The first launch without a radar says what the app does and why it
    /// asks for location before iOS asks (#119). Once answered, never again.
    @AppStorage("stratoscan.welcomed") private var welcomed = false
    /// The map's color key (#222), open or folded: folded until opened,
    /// then as it was left.
    @AppStorage("stratoscan.colorKeyOpen") private var colorKeyOpen = false
    /// Where the words at the bottom (and the invite) are, and the color
    /// key, in global coordinates, and how far the key is raised to stay
    /// off them (#222): the open card covered the iPad's status line.
    @State private var footerBox: CGRect = .zero
    @State private var colorKeyBox: CGRect = .zero
    @State private var colorKeyLift: CGFloat = 0
    /// The header and the follow and watch chips under it, in global
    /// coordinates: the open key's card stops below them (#222).
    @State private var topBox: CGRect = .zero
    @State private var showWelcome = false
    @State private var welcome = Welcome()
    /// Where the screen's controls and words are, for the tags to keep
    /// clear of (#121): they slid under the header and hid RESET VIEW.
    @State private var keepOut: [CGRect] = []
    /// "Go to a place" (#211).
    @State private var showGoTo = false
    /// The location arrow was tapped with no location to be had: says why,
    /// and offers to turn it on (#211).
    @State private var showLocationOff = false
    /// A word under the header after the location arrow (#121).
    @State private var arrowNote: String?
    // Wall mode's "LEAVE WALL MODE" label: shown for a while after each tick.
    @State private var wallHintShown = false
    @State private var wallHintTick = 0
    @State private var showCredits = false
    /// The aircraft the details sheet last showed, kept while it slides away.
    @State private var sheetHex: String?
    /// The details sheet is up, or still sliding away, and what to open once
    /// it has gone (#224).
    @State private var detailsUp = false
    @State private var afterDetails: (() -> Void)?
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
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
    /// A tap in wall mode names the way out again, unless it left an aircraft
    /// chosen (#213): tapping an aircraft, or its details, opens them and the
    /// button stays as it was; a tap on the empty map clears the choice and
    /// names it. The radar settles what a single tap chose only once a double
    /// tap is ruled out, so this looks a moment later.
    private func wallTapped() {
        guard inWallMode else { return }
        DispatchQueue.main.asyncAfter(deadline: .now() + ContentView.wallTapSettle) {
            if inWallMode && viewModel.selectedHex == nil { wallHintTick += 1 }
        }
    }
    static let wallTapSettle = 0.5
    /// Its button, where the top bar has room: with Go to a place there are
    /// seven buttons, and a narrow Split View window (320 pt) cut the outer
    /// two in half (#211 review, 2026-12-17). Such a window is no wall screen.
    private func showsWallButton(_ width: CGFloat) -> Bool { canWallMode && width >= 420 }
    /// The watches' button, where the bar has room for a seventh: every
    /// iPhone does (seven discs and five gaps are 348 pt), a 320 pt Split
    /// View window does not, and there the list is reached from Settings.
    private func showsWatchButton(_ width: CGFloat) -> Bool { width >= 360 }
    /// Text and controls, scaled up on the bigger screen.
    private var ui: CGFloat { isPad ? 1.4 : 1 }

    // In five parts, each adding to the one before: as one chain the older
    // Xcode that GitHub's scan uses gives up on its types (#228).
    var body: some View { withWatches }

    private var screen: some View {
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

                RadarView(viewModel: viewModel, santa: santa, uiScale: ui, keepOut: keepOut, safeArea: geo.safeAreaInsets)
                    .ignoresSafeArea()

                // The logo and the lines under it move with the buttons, and
                // fit the room the buttons leave (ClearOfScreenCorners).
                let corners = ClearOfScreenCorners.extra(geo.safeAreaInsets)
                VStack {
                    // Measured as one, so the open color key stops below
                    // the header and its chips (#222).
                    VStack {
                        hud(geo.size.width - corners.leading - corners.trailing, wall: showsWallButton(geo.size.width)).keepsTagsOut()
                        if viewModel.followHex != nil {
                            // Clear of the iPad's details panel, which comes
                            // down over the middle of the top (#147 follow-up).
                            // Tags keep out of where it is drawn: measured
                            // before the offset, they kept out of where it was
                            // not (review, 2026-12-17).
                            followChip
                                .keepsTagsOut()
                                .offset(x: isPad && viewModel.selectedHex != nil ? -(panelW + 16) / 2 : 0)
                                .padding(.top, 4)
                                .transition(.opacity)
                        }
                        if !inWallMode && (santa.riding || viewModel.followHex == nil && viewModel.selectedHex == nil) {
                            SantaChip(santa: santa, viewModel: viewModel, ui: ui).keepsTagsOut().padding(.top, 4)
                        }
                        // A watched flight's moment, or the flight in the air (#161, #166).
                        WatchChip(viewModel: viewModel, showing: watchesOverDetails).keepsTagsOut().padding(.top, 4)
                    }
                    .background(GeometryReader { g in
                        Color.clear.preference(key: TopBoxKey.self, value: g.size == .zero ? .zero : g.frame(in: .global))
                    })
                    Spacer()
                    // Measured as one, so the color key sits above these
                    // words wherever it would be over them (#222).
                    VStack {
                        if wantsAddPill { addPill.keepsTagsOut() } else if wantsInvite { invitePill.keepsTagsOut() }
                        footer(geo).keepsTagsOut()
                    }
                    .background(GeometryReader { g in
                        Color.clear.preference(key: FooterBoxKey.self, value: g.size == .zero ? .zero : g.frame(in: .global))
                    })
                }
                .padding(.top, 8)
                .clearOfScreenCorners()

                // No night dimming of our own, in wall mode or out of it (#214):
                // the iPhone's or iPad's own Auto-Brightness, Dark Mode and
                // Night Shift decide, as for any other app.
                if inWallMode {
                    // Wall mode: one quiet way out, top right. It says what
                    // it is when wall mode starts, when the app opens in it,
                    // and after a tap on the empty map (#123: a tester stuck
                    // in wall mode saw no Settings and took the old faint icon
                    // for map furniture). A tap that picks an aircraft leaves
                    // it alone (#213).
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
                        // around you and your radar's (roadmap 2.21). With
                        // no location to be had it says why and offers to turn
                        // it on, and leaves the map alone (#211).
                        Button {
                            if location.off && !(viewModel.hasRadar && viewModel.centreOnMe) { overDetails { showLocationOff = true }; return }
                            location.start()
                            viewModel.locationOff = location.notComing      // asked again, if iOS's yes had lapsed
                            viewModel.tapLocationArrow()
                            let note = viewModel.restsOnPhone || viewModel.centreOnMe
                                ? (viewModel.me == nil ? "FINDING YOU…" : "AROUND YOU · \(rangeText)")
                                : (viewModel.isDemo ? "BACK TO THE DEMO" : "BACK TO YOUR RADAR")
                            withAnimation { arrowNote = note }
                        } label: {
                            Image(systemName: viewModel.onPhone ? "location.fill" : "location")
                                .topBarIcon(pal, tint: viewModel.onPhone ? Color(hex: "#93c5fd") : nil)
                        }
                        .accessibilityLabel(viewModel.hasRadar && viewModel.centreOnMe ? "Center on the radar" : "Center on me")
                        .help(viewModel.hasRadar ? "Center on me, or back on the radar" : "Back to the aircraft around you")
                        // Sky view: the aircraft over the camera image (roadmap 2.5).
                        Button { overDetails { skyFocus = nil; showSky = true } } label: {
                            Image(systemName: "binoculars")
                                .topBarIcon(pal)
                        }
                        .accessibilityLabel("Sky view")
                        Spacer()
                        // Anywhere in the world, by airport or city (#211).
                        // Not in the demo, which has aircraft only where it
                        // was recorded.
                        if !viewModel.isDemo {
                            Button { overDetails { showGoTo = true } } label: {
                                Image(systemName: "magnifyingglass")
                                    .topBarIcon(pal)
                            }
                            .accessibilityLabel("Go to a place")
                            .help("Find an airport or a city and go there")
                        }
                        // My flights and aircraft (#161).
                        if showsWatchButton(geo.size.width) {
                            Button { overDetails { showWatches = true } } label: {
                                Image(systemName: "airplane")
                                    .topBarIcon(pal)
                            }
                            .accessibilityLabel("My flights and aircraft")
                        }
                        // The logbook: what this radar has seen (roadmap 2.5).
                        Button { overDetails { showLogbook = true } } label: {
                            Image(systemName: "book.closed")
                                .topBarIcon(pal)
                        }
                        .accessibilityLabel("Logbook")
                        if showsWallButton(geo.size.width) {
                            // Wall mode: an iPad as a second radar screen.
                            Button { wallMode = true } label: {
                                Image(systemName: "arrow.up.left.and.arrow.down.right")
                                    .topBarIcon(pal)
                            }
                            .accessibilityLabel("Wall mode")
                        }
                        Button {
                            overDetails { showSettings = true }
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
            .onChange(of: detailsInSheet ? viewModel.selectedHex : nil) { _, _ in raiseForDetails(full) }
            // the view put on a followed aircraft, with the details open
            .onChange(of: viewModel.followCentred ? viewModel.followHex : nil) { _, hex in if hex != nil { raiseForDetails(full) } }
            // turned, or folded
            .onChange(of: full) { _, size in raiseForDetails(size) }
        }
        .background(pal.bg)
        // sheets, settings and the details panel follow the theme
        .preferredColorScheme(pal.dark ? .dark : .light)
        .statusBarHidden(true)
        .overlay(alignment: .bottomTrailing) {
            // not over the iPad's details panel, which reaches that corner
            if !showWelcome && !(isPad && viewModel.selectedHex != nil) { mapCredit.keepsTagsOut() }
        }
        .overlay(alignment: .bottomLeading) {
            // The color key (#222), opposite the credits: the iPad's details
            // panel is on the right, so it stays while they are open. In
            // wall mode too, folded and faint as the credits are: a wall
            // screen is read by people who never open Settings.
            if !showWelcome { colorKey }
        }
        .task { await santa.run(viewModel) }
        .onPreferenceChange(KeepOutKey.self) { rects in keepOut = rects }
        .onPreferenceChange(FooterBoxKey.self) { box in footerBox = box; liftColorKey() }
        .onPreferenceChange(ColorKeyBoxKey.self) { box in colorKeyBox = box; liftColorKey() }
        .onPreferenceChange(TopBoxKey.self) { box in topBox = box }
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
                WelcomeView(page: welcome.page, pal: pal, ui: ui,
                            answer: answerWelcome,
                            addFlight: {
                                // Past the words about location, so iOS isn't
                                // asked yet: held, and not a no (#242).
                                location.hold()
                                finishWelcome()
                                viewModel.lookAround()
                                addFlight = true
                            },
                            live: { finishWelcome(); location.start() },
                            without: {
                                // a no, kept as one: iOS is never asked (#211)
                                location.allowed = false
                                finishWelcome()
                                viewModel.lookAround()
                            },
                            demo: { finishWelcome(); viewModel.setDemo(true) },
                            haveRadar: { finishWelcome(); showSettings = true })
                .transition(.opacity)
            }
        }
    }

    private var liveScreen: some View {
        screen
        .onAppear {
            syncHasRadar()
            // Only on a first launch with nothing set up and iOS not yet
            // asked: anyone who has answered the location prompt has met the
            // app already.
            if !welcomed {
                if !viewModel.hasRadar && !viewModel.isDemo && location.undecided && location.allowed {
                    welcome = Welcome(use: use)
                    showWelcome = true
                    viewModel.placeWaitHeld = true
                } else { welcomed = true }
            }
            viewModel.start()
            if viewModel.wantsLocation && !showWelcome { location.startByItself() }
            if viewModel.wantsLook { location.look(isAway: viewModel.isAway) }
        }
        // Away from home the map opens where the phone is (#236). The look
        // ends when the radar answers; without it, start() takes it on.
        .onChange(of: viewModel.wantsLook) { _, wants in
            if wants { location.look(isAway: viewModel.isAway) } else if !viewModel.wantsLocation { location.endLook() }
        }
        .onChange(of: pairing.radars.count) { _, _ in syncHasRadar() }
        .onChange(of: pairing.radars.count) { was, now in if now > was { radarCame() } }
        // The network's view of the sky around you needs the phone's location.
        .onChange(of: viewModel.wantsLocation) { _, wants in if wants && !showWelcome { location.startByItself() } }
        // "I have a radar" from the welcome, and Settings closed unpaired:
        // the sky around the phone, which needs its location
        .onChange(of: showSettings) { _, open in if !open && viewModel.wantsLocation && !showWelcome { location.startByItself() } }
        .onChange(of: viewModel.centreOnMe) { _, on in if on { location.start() } }
        // back from the background: say "connecting" until the radar answers
        .onChange(of: scenePhase) { _, phase in
            if phase == .active { syncHasRadar(); viewModel.resume(); if inWallMode { wallHintTick += 1 } }
            // left before the radar answered, nothing above changes: a look of its own (#236)
            if phase == .active, viewModel.wantsLook { location.look(isAway: viewModel.isAway) }
            if phase == .background { location.endLook() }
            // a follow outlives iOS ending the app in the background (#147)
            if phase == .background { viewModel.keepFollow() }
            // and so does where the map is (#211)
            if phase == .background { viewModel.leaveScreen() }
        }
        .onReceive(location.$coordinate) { viewModel.me = $0 }
        // No location to wait for (refused, turned off in Settings here, or
        // "Allow Once" over): the map does without it at once (#211, 2026-12-17).
        .onChange(of: location.notComing, initial: true) { _, none in viewModel.locationOff = none }
        // turned on again in Settings: started now if the view wants it
        .onChange(of: location.allowed) { _, on in if on && viewModel.wantsLocation && !showWelcome { location.start() } }
        // An alert was tapped (#61): its aircraft's details, and the view on it.
        .onReceive(PushManager.shared.$openHex) { hex in
            guard let hex else { return }
            PushManager.shared.openHex = nil
            showSky = false; showLogbook = false; showSettings = false; showWatches = false
            if viewModel.plane(hex) != nil {
                viewModel.follow(hex)
                // a hidden aircraft is not followed, so the view stays as it was
                if viewModel.followHex == hex, viewModel.rangeNm > 5 { viewModel.setRange(5) }
            }
            viewModel.selectedHex = hex
        }
        // A watch alert was tapped (#159): WatchesHost opens what it is about.
        .onReceive(PushManager.shared.$openWatch) { tap in
            if tap != nil { showSky = false; showLogbook = false; showSettings = false; viewModel.selectedHex = nil }
        }
        .onDisappear { viewModel.stop() }
        .animation(.easeOut(duration: 0.2), value: viewModel.selectedHex)
        .animation(.easeOut(duration: 0.2), value: viewModel.followHex)
        .onAppear {
            if wallMode && !canWallMode { wallMode = false }   // a phone left in wall mode by an older build
            UIApplication.shared.isIdleTimerDisabled = inWallMode
        }
        .onChange(of: wallMode) { _, on in
            UIApplication.shared.isIdleTimerDisabled = on && canWallMode
            if on { wallHintTick += 1 }
        }
        // In wall mode a tap on the empty map also names the way out again;
        // it doesn't take the tap from the radar (an aircraft still opens).
        .simultaneousGesture(TapGesture().onEnded { wallTapped() },
                             including: inWallMode ? .all : .subviews)
        .task(id: wallHintTick) {
            // tick 0 runs at launch: an app that opens in wall mode says so
            guard inWallMode else { wallHintShown = false; return }
            withAnimation { wallHintShown = true }
            try? await Task.sleep(for: .seconds(8))
            if !Task.isCancelled { withAnimation { wallHintShown = false } }
        }
    }

    private var sheets: some View {
        liveScreen
        .onChange(of: viewModel.selectedHex, initial: true) { _, hex in if let hex { sheetHex = hex } }
        // One sheet for whichever aircraft is chosen, not a sheet per
        // aircraft (sheet(item:)): a tap on another on the live map changes
        // what it shows, and it stays up at the height it has (#224).
        .sheet(isPresented: Binding(
            get: { detailsInSheet },
            set: { shown in
                // Closed because the iPhone Duo unfolded: the same aircraft
                // stays selected and its details move to the side panel (#101).
                if shown || viewModel.detailsInPanel || showSky { return }
                viewModel.selectedHex = nil
            }), onDismiss: openAfterDetails) {
            Group {
                if let hex = viewModel.selectedHex ?? sheetHex {
                    AircraftDetailView(viewModel: viewModel, location: location, hex: hex,
                                       findInSky: { findInSky(hex) }, inPanel: false)
                        .id(hex)        // its photo and notes are that aircraft's
                }
            }
            .onAppear { detailsUp = true }
            .presentationDetents([.medium, .large])
            // the map stays bright and live above it (#224)
            .presentationBackgroundInteraction(.enabled(upThrough: .medium))
            .presentationDragIndicator(.visible)
            // no dimmed map to tap: VoiceOver's own way to close it
            .accessibilityAction(.escape) { viewModel.selectedHex = nil }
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
            SettingsView(viewModel: viewModel, location: location, openWatches: {
                // after Settings has gone: one presentation at a time
                DispatchQueue.main.asyncAfter(deadline: .now() + 0.45) { showWatches = true }
            }).environmentObject(pairing).environmentObject(PushManager.shared)
                .environmentObject(setup)
        }
        .sheet(isPresented: $showGoTo) {
            GoToView { airport in
                showGoTo = false
                viewModel.goTo(airport.place)
            }
            .preferredColorScheme(pal.dark ? .dark : .light)
        }
    }

    private var dialogs: some View {
        sheets
        .alert("StratoScan isn't using your location", isPresented: $showLocationOff) {
            Button(location.denied ? "Open Settings" : "Use My Location") {
                location.turnOn()
                // asked for with the arrow: the view goes there when found
                if !location.off { viewModel.locationOff = false; viewModel.tapLocationArrow() }
            }
            Button("Not Now", role: .cancel) {}
        } message: {
            Text(location.denied
                 ? "Location is off for StratoScan in this device's Settings. With it on, this button shows the aircraft around you."
                 : "“Use my location” is off in the app's Settings. With it on, this button shows the aircraft around you.")
        }
        .confirmationDialog("Pair with this radar?", isPresented: Binding(
            get: { pairing.pendingLink != nil && watchesGone },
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
            get: { setup.pendingLink != nil && watchesGone },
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
            get: { setup.unprotectedLink != nil && watchesGone },
            set: { if !$0 { setup.unprotectedLink = nil } }), titleVisibility: .visible) {
            Button("Continue") { setup.confirmUnprotected() }
            Button("Cancel", role: .cancel) { setup.unprotectedLink = nil }
        } message: {
            Text(RadarSetup.unprotectedQuestion(onSetupNetwork: setup.unprotectedLink?.onSetupNetwork ?? true))
        }
        .alert(pairing.message ?? "", isPresented: Binding(
            get: { pairing.message != nil && !showSettings && watchesGone },
            set: { if !$0 { pairing.message = nil } })) {
            Button("OK", role: .cancel) { pairing.message = nil }
        }
    }

    private var withWatches: some View {
        dialogs
        // The watched flights and aircraft (#161): their tracker, for every
        // screen above, and their list.
        .modifier(WatchesHost(viewModel: viewModel, showing: $showWatches, up: $watchesUp, adding: $addFlight,
                              mayOpen: { listOpening.allowed }))
        // A link opened from outside the app: its question can't show over
        // the list, so the list goes (#242).
        .onChange(of: linksWaiting) { was, now in
            if zip(was, now).contains(where: { !$0 && $1 }) { closeWatches() }
        }
    }

    /// The questions and words a link brings, each waiting or not.
    private var linksWaiting: [Bool] {
        [pairing.pendingLink != nil, setup.pendingLink != nil, setup.unprotectedLink != nil, pairing.message != nil]
    }
    private var watchesGone: Bool { !showWatches && !watchesUp }
    private func closeWatches() {
        guard !watchesGone else { return }
        showWatches = false
        // never a question that can't come up, should the sheet's end go unsaid
        DispatchQueue.main.asyncAfter(deadline: .now() + 1.5) { if !showWatches { watchesUp = false } }
    }

    /// Whether anything but the flights keeps a launch on the map (#242).
    private var listOpening: ListOpening {
        ListOpening(use: use, following: viewModel.followHex != nil, welcome: showWelcome,
                    demo: viewModel.isDemo, wall: inWallMode,
                    tapped: PushManager.shared.openHex != nil || PushManager.shared.openWatch != nil,
                    link: linksWaiting.contains(true), setup: setup.active,
                    sheet: anySheet, selected: viewModel.selectedHex != nil,
                    // not the environment's phase: read long after this view was made
                    background: UIApplication.shared.applicationState == .background)
    }
    private var anySheet: Bool {
        showSky || showLogbook || showSettings || showInvite || showGoTo || showCredits || showLocationOff
            || detailsUp || addFlight || !watchesGone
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
        return Button { overDetails { showCredits = true } } label: {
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

    /// The color key (#222), naming only what the map draws now: the
    /// watched, estimated and badge rows only while RadarView drew them on
    /// the screen in its last frame (viewModel.keyMarks).
    private var colorKey: some View {
        let drawn = viewModel.keyMarks
        return ColorKey(pal: pal, ui: ui,
                        network: viewModel.notHeardCount > 0 || viewModel.networkCount > 0,
                        hasRadar: viewModel.hasRadar && !viewModel.isDemo,
                        following: viewModel.followHex != nil,
                        watched: drawn.watched,
                        estimate: drawn.estimate,
                        watchPath: drawn.path,
                        badge: drawn.badge,
                        wall: inWallMode, open: $colorKeyOpen,
                        cardCap: ColorKey.cardCap(keyBottom: colorKeyBox.maxY, top: topBox))
            .keepsTagsOut()
            .background(GeometryReader { g in
                Color.clear.preference(key: ColorKeyBoxKey.self, value: g.frame(in: .global))
            })
            .padding(.leading, 4).padding(.bottom, 2 + colorKeyLift)
    }

    /// Raises the color key, open or folded, just above the words at the
    /// bottom when it would be over them, at any width: on a wide screen
    /// they are clear of it, centered, and it stays in the corner.
    private func liftColorKey() {
        let lift = ColorKey.lift(key: colorKeyBox, raisedBy: colorKeyLift, footer: footerBox)
        if abs(lift - colorKeyLift) > 0.5 { colorKeyLift = lift }
    }

    private func finishWelcome() {
        welcomed = true
        viewModel.placeWaitHeld = false
        withAnimation(.easeOut(duration: 0.2)) { showWelcome = false }
    }

    /// The first launch's question, or Skip (nil), which writes nothing (#242).
    private func answerWelcome(_ answer: Use?) {
        if let answer { storedUse = answer.rawValue }
        if welcome.answer(answer) { finishWelcomeWithRadar() }
    }

    /// A radar paired or set up while the welcome is up (#242). A setup's own
    /// answer becomes this phone's too; not one given on a phone in use.
    private func radarCame() {
        guard showWelcome else { return }
        if case .setUp(let asked?) = pairing.arrival, use == nil { storedUse = asked.rawValue }
        // The words about location may never be seen now: iOS isn't asked by
        // itself, at the first opening away from home say. Here and not at
        // the welcome's end, which closing the app would skip.
        if !welcome.explained { location.hold() }
        if welcome.came(pairing.arrival) { finishWelcomeWithRadar() }
    }

    /// Nothing is asked of iOS here. The map opens without waiting for a
    /// fix, until the radar answers.
    private func finishWelcomeWithRadar() {
        finishWelcome()
        if location.undecided { viewModel.lookAround() }
    }

    /// Someone who follows flights, with none to come and none in the air:
    /// the way to add one (#242), where the invitation goes, radar or not.
    private var wantsAddPill: Bool {
        use == .flights && !addPillDismissed && !viewModel.isDemo && !inWallMode && !watches.readOnly
            && !WatchRules.hasFlightAhead(watches: watches.watches, now: WatchList.now())
    }

    private var addPill: some View {
        pill(WatchWords.addFlight, symbol: "plus", open: { overDetails { addFlight = true } },
             close: { addPillDismissed = true })
    }

    /// Without a radar, on the sky around the phone, until its owner puts it
    /// away: the way to what a radar adds. Not over the demo, wall mode, or
    /// the words about location being off.
    private var wantsInvite: Bool {
        !viewModel.hasRadar && !viewModel.isDemo && !inviteDismissed && !inWallMode
            && viewModel.networkOn && viewModel.hasViewCentre && !viewModel.networkFailing
    }

    private var invitePill: some View {
        pill("See what a StratoScan radar adds", symbol: "antenna.radiowaves.left.and.right",
             open: { overDetails { showInvite = true } }, close: { inviteDismissed = true })
    }

    /// One thing to tap above the words at the bottom, and a cross.
    private func pill(_ words: String, symbol: String, open: @escaping () -> Void, close: @escaping () -> Void) -> some View {
        HStack(spacing: 0) {
            Button(action: open) {
                Label(words, systemImage: symbol)
                    .font(.system(size: 13 * ui, weight: .semibold))
                    .lineLimit(1).minimumScaleFactor(0.8)
                    .padding(.leading, 14).padding(.vertical, 10)
            }
            Button { withAnimation { close() } } label: {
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

    /// From an aircraft's details to Sky view, looking for it.
    private func findInSky(_ hex: String) {
        skyFocus = hex
        viewModel.selectedHex = nil
        // after the details sheet has gone: one presentation at a time
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.45) { showSky = true }
    }

    /// The details are in a sheet: the iPad shows them in its side panel
    /// instead (and not under Sky view: folding there waits till it closes).
    private var detailsInSheet: Bool { !isPad && !showSky && viewModel.selectedHex != nil }

    /// Opens a screen from the map's own buttons, which stay live over the
    /// details sheet (#224). SwiftUI shows one presentation at a time, so the
    /// sheet goes first, and the last button tapped while it goes wins.
    private func overDetails(_ open: @escaping () -> Void) {
        guard detailsUp || detailsInSheet else { open(); return }
        afterDetails = open
        viewModel.selectedHex = nil
        if !detailsUp { openAfterDetails(); return }        // chosen this moment: no sheet yet
        // never a dead button, should the sheet's end go unsaid
        DispatchQueue.main.asyncAfter(deadline: .now() + 1.5) { if afterDetails != nil { openAfterDetails() } }
    }
    /// The details sheet has gone.
    private func openAfterDetails() {
        detailsUp = false
        guard let open = afterDetails else { return }
        afterDetails = nil
        // an aircraft tapped while it went
        if detailsInSheet { viewModel.selectedHex = nil }
        open()
    }
    private var watchesOverDetails: Binding<Bool> {
        Binding(get: { showWatches },
                set: { on in if on { overDetails { showWatches = true } } else { showWatches = false } })
    }

    /// Raises the picture when the details' aircraft would be under their
    /// sheet (#224), and lowers it when they close. One off the screen is
    /// left there: the owner moved the map off it.
    private func raiseForDetails(_ size: CGSize) {
        guard detailsInSheet, size.height > size.width, !santa.riding else {
            viewModel.shiftForDetails(to: 0, still: reduceMotion)
            return
        }
        let r = RadarView.radius(size)
        // The followed one is in the middle, wherever the picture was raised to.
        if viewModel.followCentred, viewModel.followHex == viewModel.selectedHex {
            viewModel.shiftForDetails(to: Self.detailsShift(y: size.height / 2, height: size.height, radius: r, now: 0),
                                      still: reduceMotion)
            return
        }
        guard let hex = viewModel.selectedHex, let p = viewModel.plane(hex), let o = viewModel.offset(p) else { return }
        let k = r / CGFloat(viewModel.rangeNm)
        let at = CGPoint(x: size.width / 2 + CGFloat(o.east) * k, y: size.height / 2 - CGFloat(o.north) * k)
        guard CGRect(origin: .zero, size: size).contains(at) else { return }
        viewModel.shiftForDetails(to: Self.detailsShift(y: at.y, height: size.height, radius: r, now: viewModel.detailsShift),
                                  still: reduceMotion)
    }
    /// The medium sheet's top is about halfway up: an aircraft below 45% of
    /// the height goes to 36%, between the header and the sheet.
    static func detailsShift(y: CGFloat, height: CGFloat, radius: CGFloat, now: Double) -> Double {
        guard y > height * 0.45, radius > 0 else { return now }
        return now + Double((y - height * 0.36) / radius)
    }

    /// The logo sits centered between the top bar's two groups of buttons. On
    /// an iPhone the left group (labels, location, Sky view: three buttons on
    /// discs, 44 pt each) reached into it (2026-10-13: "the binoculars
    /// overlaps the StratoScan icon"). So it is sized to the gap that is left
    /// on both sides of the center, and on a phone so narrow that it would be
    /// too small to read, it moves below the buttons instead.
    /// The gap between the top bar's buttons.
    static let barSpacing: CGFloat = 8

    private func logoLayout(_ width: CGFloat, wall: Bool) -> (height: CGFloat, below: Bool) {
        let full = 32 * ui
        if inWallMode { return (full, false) }        // no buttons up there
        // the wider group: four discs on the right (Go to, the watches, the
        // logbook, Settings) and the three gaps between them (the gaps were
        // left out, and the binoculars covered the logo's edge). With the
        // fourth (#161) no iPhone has the room, and the logo goes below.
        // (an iPad's right-hand group has a fifth, wall mode, #211)
        let group: CGFloat = 4 * 44 + 3 * Self.barSpacing + (wall ? 44 + Self.barSpacing : 0)
        let gap = width - 2 * (group + 8)              // centered: clear of it on both sides
        let fit = gap / StratoScanLogo.widthPerHeight
        if fit >= full { return (full, false) }
        if fit >= 22 { return (fit, false) }        // the wordmark still about 9 pt high
        return (full, true)
    }

    private func hud(_ width: CGFloat, wall: Bool) -> some View {
        let logo = logoLayout(width, wall: wall)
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

    /// The follow, under the header (#147 follow-up, 2026-12-17): the owner
    /// zooms and moves the map with the details closed and the aircraft
    /// still followed. Its name opens its details; the recenter button,
    /// shown while the view is off it, puts the view back on it at the zoom
    /// it has; the cross ends the follow, and forgets the one kept on the
    /// phone. In the follow mark's color, styled as RESET VIEW. On a wall
    /// screen, with no one there to use them, only its name (review,
    /// 2026-12-17).
    private var followChip: some View {
        let name = viewModel.followName
        let searching = viewModel.followSearching
        // VoiceOver can't see the radar's pointer at the edge: the chip says it
        let offScreen = !viewModel.followCentred && viewModel.followPointerRect != nil ? ", off the screen" : ""
        let color = pal.follow
        let font = Font.system(size: 12 * ui, weight: .semibold, design: .monospaced)
        return HStack(spacing: 0) {
            Button {
                if let h = viewModel.followHex { viewModel.selectedHex = h }
            } label: {
                // A watched flight that is missing is not being looked for: it is
                // out of coverage, and shown where it should be by now (#170).
                Label(viewModel.followOutOfCoverage ? "\(name) · OUT OF COVERAGE, ESTIMATED"
                      : searching ? "LOOKING FOR \(name)" : "FOLLOWING \(name)", systemImage: "scope")
                    .font(font).tracking(1)
                    .lineLimit(1).minimumScaleFactor(0.65)
                    .padding(.leading, 14 * ui).padding(.trailing, (inWallMode ? 14 : 8) * ui)
                    .frame(minHeight: 40 * ui)
                    .contentShape(Rectangle())
            }
            .accessibilityLabel((viewModel.followOutOfCoverage ? "\(name), out of coverage, estimated position, followed"
                                 : searching ? "Looking for \(name), followed" : "Following \(name)") + offScreen)
            .accessibilityHint("Shows its details")
            if !viewModel.followCentred && !inWallMode {
                Button { viewModel.recentreOnFollow() } label: {
                    Image(systemName: "location.viewfinder")
                        .font(.system(size: 15 * ui, weight: .semibold))
                        .frame(minWidth: 40 * ui, minHeight: 40 * ui)
                        .contentShape(Rectangle())
                }
                .accessibilityLabel("Center on \(name)")
                .transition(.opacity)
            }
            if !inWallMode {
                Button { viewModel.followOnly.toggle() } label: {
                    Image(systemName: viewModel.followOnly ? "eye.slash" : "eye")
                        .font(.system(size: 14 * ui, weight: .semibold))
                        .frame(minWidth: 40 * ui, minHeight: 40 * ui)
                        .contentShape(Rectangle())
                }
                .accessibilityLabel(viewModel.followOnly ? "Show other aircraft" : "Hide other aircraft")
                Button { viewModel.stopFollowing() } label: {
                    Image(systemName: "xmark")
                        .font(.system(size: 12 * ui, weight: .bold))
                        .frame(minWidth: 40 * ui, minHeight: 40 * ui)
                        .contentShape(Rectangle())
                }
                .accessibilityLabel("Stop following \(name)")
            }
        }
        .buttonStyle(.plain)
        .foregroundColor(color.opacity(searching ? 0.75 : 1))
        .background(color.opacity(0.14), in: Capsule())
        .background(pal.bg.opacity(0.88), in: Capsule())
        .overlay(Capsule().stroke(color.opacity(searching ? 0.45 : 0.75), style: StrokeStyle(lineWidth: 1.2, dash: searching ? [4, 3] : [])))
        .padding(.horizontal, 16)
        .animation(.easeOut(duration: 0.2), value: viewModel.followCentred)
        .accessibilityElement(children: .contain)
    }

    private var countText: String {
        if santa.riding { return "1 SLEIGH" }
        if viewModel.othersHidden { return "OTHERS HIDDEN" }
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
        if santa.riding { return "RIDING WITH SANTA · \(rangeText)" }
        // Missing, it is looked for where it should be by now, and the line
        // says the place is an estimate (#147, 2026-12-17).
        // With the view moved off it, the line says where the view is, and
        // the follow chip that it is followed (#147 follow-up).
        if viewModel.followHex != nil, viewModel.followCentred, viewModel.followSearching {
            if viewModel.followOutOfCoverage {
                return "\(viewModel.followName) · OUT OF COVERAGE, ESTIMATED · \(rangeText)"
            }
            return "LOOKING FOR \(viewModel.followName) · ESTIMATED · \(rangeText)"
        }
        if let h = viewModel.followHex, viewModel.followCentred, let p = viewModel.plane(h) {
            return "FOLLOWING \(p.cs) · \(rangeText)"
        }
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
            return fromRadar(br, viewModel.placeName ?? "LOOKING") + " · " + rangeText
        }
        func place(_ c: Coordinate) -> String {
            String(format: "%.4f°%@ %.4f°%@ · ", abs(c.lat), c.lat >= 0 ? "N" : "S", abs(c.lon), c.lon >= 0 ? "E" : "W") + rangeText
        }
        // Neither the person's place nor their radar's: said plainly, with
        // what the map is on instead (#211, 2026-12-17). Allowed but with no
        // fix yet, as in an airliner, is not the same as not used.
        if viewModel.withoutLocation {
            return (location.notComing || !viewModel.wantsLocation ? "NOT USING YOUR LOCATION\n" : "YOUR LOCATION NOT FOUND YET\n")
                + ((viewModel.placeName ?? viewModel.nearName).map { $0 + " · " + rangeText } ?? place(viewModel.keptCentre))
        }
        // (and a radar out of reach whose place was never read, #211)
        if !viewModel.isDemo && (!viewModel.hasRadar || viewModel.home == nil && !viewModel.connecting) {
            // Without a radar the view rests on the phone. It said "FINDING
            // YOU…" for as long as the center-on-me button was untouched,
            // with the map already on the phone (2026-11-15).
            if let moved = viewModel.panCentre { return (viewModel.placeName ?? viewModel.nearName).map { $0 + " · " + rangeText } ?? place(moved) }
            if viewModel.me != nil { return "AROUND YOU · " + rangeText }
            return "FINDING YOU…"
        }
        if location.looking, viewModel.mayGoToPhone { return "FINDING YOU…" }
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
            // this is before the phone's location is here. Not for long: after
            // 10 s, or at once with the button, or with the location refused
            // or turned off, the map opens at a start place (#211,
            // 2026-12-17; it waited here for good, on an empty sea).
            VStack(spacing: 8) {
                HStack(spacing: 8) {
                    ProgressView().controlSize(.small).tint(pal.textDim)
                    Text("FINDING YOU…").font(mono).tracking(2).foregroundColor(pal.textDim)
                }
                Button { viewModel.lookAround() } label: {
                    Label("Look around now", systemImage: "map")
                        .font(.system(size: 14 * ui, weight: .semibold))
                        .padding(.horizontal, 16).padding(.vertical, 11)
                        .foregroundColor(pal.mid)
                        .background(pal.mid.opacity(0.14), in: Capsule())
                        .background(pal.bg.opacity(0.88), in: Capsule())
                        .overlay(Capsule().stroke(pal.mid.opacity(0.5), lineWidth: 1))
                        .contentShape(Capsule())
                }
                .buttonStyle(.plain)
                .accessibilityHint("Opens the map without waiting for your location")
                if !viewModel.hasRadar {
                    Button("Or try the demo") { viewModel.setDemo(true) }
                        .font(.system(size: 13 * ui, weight: .medium)).foregroundColor(pal.mid)
                }
            }
            .padding(.bottom, pad)
        } else if viewModel.connecting {
            HStack(spacing: 8) {
                ProgressView().controlSize(.small).tint(pal.textDim)
                Text(viewModel.hasRadar ? "CONNECTING TO YOUR RADAR…" : viewModel.aroundMe ? "FINDING AIRCRAFT AROUND YOU…" : "FINDING AIRCRAFT…")
                    .font(mono).tracking(2).foregroundColor(pal.textDim)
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
            // (around the phone only when that is where the view is: not on a
            // followed aircraft, nor at a start place, #211)
            let why = !viewModel.hasRadar ? (viewModel.aroundMe ? "PUBLIC NETWORK · AROUND YOU" : "PUBLIC NETWORK")
                : (!viewModel.connected && (!viewModel.beyondRadar || viewModel.home == nil) ? "YOUR RADAR IS OUT OF REACH" : "BEYOND YOUR RADAR")
            let covered = NetworkFeed.discs(around: viewModel.keptCentre, halfNm: viewModel.rangeNm).coveredNm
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
                            viewModel.locationOff = location.notComing
                            viewModel.showAroundMe()
                        } label: {
                            Label(location.off ? "See live aircraft" : "See aircraft around you", systemImage: location.off ? "map" : "location.viewfinder")
                                .font(.system(size: 14 * ui, weight: .semibold))
                                .padding(.horizontal, 16).padding(.vertical, 9)
                                .foregroundColor(pal.mid)
                                .background(pal.mid.opacity(0.14), in: Capsule())
                                .overlay(Capsule().stroke(pal.mid.opacity(0.5), lineWidth: 1))
                        }
                        .buttonStyle(.plain)
                        Text("Live, from \(NetworkCredit.current.name). To find them, the app asks StratoScan's service about an area within about 30 miles of \(location.off ? "the map's middle" : "you").")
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

/// The map's color key (#222): a TestFlight tester asked what the colors
/// of the aircraft's boxes mean. Folded, a chip with the four altitude
/// colors; a tap opens a card with what each color and mark means. It names
/// only what the map draws now: the network's half-filled marks while there
/// are any, the follow ring while an aircraft is followed, a watched one's
/// ring, an estimate, a watched flight's path and the airline badge only
/// while one is drawn on the screen.
/// The altitude rows are Palette.altBands, colored by Palette.altColor, so
/// the key and the map can't disagree, and it follows the theme at once.
/// The words are in the theme's text color: the colors are on the marks
/// beside them, where they can be told apart on any map.
struct ColorKey: View {
    let pal: Palette
    let ui: CGFloat
    /// What the map draws now.
    let network: Bool
    let hasRadar: Bool
    let following: Bool
    let watched: Bool
    let estimate: Bool
    let watchPath: Bool
    let badge: Bool
    /// Wall mode: folded, it is as quiet as the map credits.
    let wall: Bool
    @Binding var open: Bool
    /// The open card's tallest, in points (cardCap): past it, it scrolls.
    var cardCap: CGFloat? = nil

    /// The smallest place to tap, either way, in points (Apple's 44).
    static let tapSide: CGFloat = 44
    /// Round the chip and the card, inside the place to tap.
    static let tapPad: CGFloat = 6
    /// Between the key and the words at the bottom, when it is above them.
    static let footerGap: CGFloat = 6

    enum Swatch { case band(Color), heard, network, follow, watched, estimate, path, badge }
    struct Row: Identifiable { let id: String; let words: String; let swatch: Swatch }

    var rows: [Row] {
        var out = Palette.altBands.map { Row(id: $0.id, words: $0.words, swatch: .band(pal.color($0))) }
        if network {
            if hasRadar {
                out.append(Row(id: "heard", words: "Filled, solid trail: heard by your radar", swatch: .heard))
                out.append(Row(id: "network", words: "Half filled, dashed trail: from the public network, not heard by your radar", swatch: .network))
            } else {
                out.append(Row(id: "network", words: "Half filled, dashed trail: from the public network", swatch: .network))
            }
        }
        if badge { out.append(Row(id: "badge", words: "Badge: the airline's colors", swatch: .badge)) }
        if following { out.append(Row(id: "follow", words: "Ring: the aircraft you are following", swatch: .follow)) }
        if watched { out.append(Row(id: "watched", words: "Ring: one of my flights or aircraft", swatch: .watched)) }
        if estimate { out.append(Row(id: "estimate", words: "Dotted outline: where it should be, not heard", swatch: .estimate)) }
        if watchPath { out.append(Row(id: "path", words: "Dashed line: the short way to its destination, an estimate", swatch: .path)) }
        return out
    }

    /// Every row, for VoiceOver, open or folded.
    var spoken: String {
        "Color key. " + rows.map { $0.words.replacingOccurrences(of: "–", with: " to ") }.joined(separator: ". ")
    }

    /// How far to raise the key, measured at `key` while raised by
    /// `raisedBy`, so that it is not over `footer` (all in one coordinate
    /// space): just above it when they would meet, else not at all. The
    /// same answer whatever it is raised by now, so it settles at once.
    static func lift(key: CGRect, raisedBy: CGFloat, footer: CGRect) -> CGFloat {
        guard !key.isEmpty, !footer.isEmpty else { return 0 }
        let bottom = key.maxY + raisedBy           // where it sits when not raised
        let side = key.minX < footer.maxX && key.maxX > footer.minX
        let meets = bottom > footer.minY && bottom - key.height < footer.maxY
        return side && meets ? max(0, bottom - footer.minY + footerGap) : 0
    }

    /// The open card's tallest, so that it never reaches `top` (the header
    /// and the follow and watch chips, in the key's coordinate space): from
    /// the key's bottom, which stays put as the card grows up, to just
    /// below them. Never less than a place to tap; nil while either is not
    /// measured yet.
    static func cardCap(keyBottom: CGFloat, top: CGRect) -> CGFloat? {
        guard keyBottom > 0, !top.isEmpty else { return nil }
        return max(tapSide, keyBottom - tapPad - top.maxY - footerGap)
    }

    var body: some View {
        Button { withAnimation(.easeOut(duration: 0.2)) { open.toggle() } } label: {
            Group {
                if open {
                    // as tall as its rows, up to cardCap; past it, it scrolls
                    HeightCap(cap: cardCap) {
                        ViewThatFits(in: .vertical) {
                            card
                            ScrollView { card }.frame(width: cardWidth)
                        }
                    }
                } else { chip }
            }
                .background(open ? pal.keyCard : pal.panel, in: RoundedRectangle(cornerRadius: 8, style: .continuous))
                .overlay(RoundedRectangle(cornerRadius: 8, style: .continuous).strokeBorder(pal.text.opacity(0.18), lineWidth: 1))
                .opacity(wall && !open ? 0.6 : 1)
                // a finger-sized place to tap, past the chip's edges
                .padding(Self.tapPad)
                .frame(minWidth: Self.tapSide, minHeight: Self.tapSide)
                .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityLabel(spoken)
        .accessibilityValue(open ? "Open" : "Folded")
        .accessibilityHint(open ? "Folds the color key away" : "Opens the color key")
    }

    private var chip: some View {
        HStack(spacing: 5 * ui) {
            Text("KEY").font(.system(size: 10 * ui, weight: .semibold, design: .monospaced)).tracking(1.5)
                .foregroundColor(pal.text)
            ForEach(Palette.altBands) { b in
                Circle().fill(pal.color(b)).frame(width: 8 * ui, height: 8 * ui)
            }
        }
        .padding(.horizontal, 10).padding(.vertical, 8)
    }

    private var card: some View {
        VStack(alignment: .leading, spacing: 6 * ui) {
            HStack {
                Text("COLOR KEY").font(.system(size: 10 * ui, weight: .semibold, design: .monospaced)).tracking(1.5)
                Spacer()
                Image(systemName: "chevron.down").font(.system(size: 10 * ui, weight: .semibold))
            }
            .foregroundColor(pal.text)
            ForEach(rows) { r in
                HStack(alignment: .center, spacing: 8 * ui) {
                    swatch(r.swatch).frame(width: 24 * ui, height: 14 * ui)
                    Text(r.words)
                        .font(.system(size: 12 * ui, weight: .medium))
                        .foregroundColor(pal.text)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
        }
        .frame(width: 180 * ui, alignment: .leading)
        .padding(10)
    }
    private var cardWidth: CGFloat { 180 * ui + 20 }

    /// Proposes no more than `cap` of height to its one view, and is that
    /// view's size: the card is as tall as its rows, never taller than cap.
    private struct HeightCap: Layout {
        let cap: CGFloat?
        func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize {
            subviews.first?.sizeThatFits(capped(proposal)) ?? .zero
        }
        func placeSubviews(in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) {
            subviews.first?.place(at: bounds.origin, proposal: ProposedViewSize(bounds.size))
        }
        private func capped(_ p: ProposedViewSize) -> ProposedViewSize {
            guard let cap else { return p }
            return ProposedViewSize(width: p.width, height: min(p.height ?? cap, cap))
        }
    }

    @ViewBuilder private func swatch(_ s: Swatch) -> some View {
        let line = { (dash: [CGFloat], color: Color) in
            Path { p in p.move(to: CGPoint(x: 0, y: 7 * ui)); p.addLine(to: CGPoint(x: 14 * ui, y: 7 * ui)) }
                .stroke(color, style: StrokeStyle(lineWidth: 1.6, lineCap: .round, dash: dash))
        }
        switch s {
        case .band(let c):
            // a tag's colored left edge, beside a blip
            HStack(spacing: 4 * ui) {
                KeyArrow().fill(c).frame(width: 9 * ui, height: 12 * ui)
                RoundedRectangle(cornerRadius: 1).fill(c).frame(width: 3 * ui, height: 12 * ui)
            }
        case .heard:
            ZStack(alignment: .leading) {
                line([], pal.text.opacity(0.8))
                KeyArrow().fill(pal.text).frame(width: 9 * ui, height: 12 * ui).offset(x: 14 * ui)
            }
        case .network:
            ZStack(alignment: .leading) {
                line([5, 4], pal.text.opacity(0.8))
                ZStack {
                    KeyArrow().fill(pal.text.opacity(0.45))
                    KeyArrow().stroke(pal.text, lineWidth: 1.2)
                }
                .frame(width: 9 * ui, height: 12 * ui).offset(x: 14 * ui)
            }
        case .badge:
            // a tag's badge: the airline's own color behind its name
            Text("ABC").font(.system(size: 7 * ui, weight: .bold, design: .monospaced))
                .foregroundColor(.white)
                .padding(.horizontal, 2).padding(.vertical, 1)
                .background(Color(hex: "#1f5fbf"), in: RoundedRectangle(cornerRadius: 2))
                .fixedSize()
        case .follow:
            // the followed one's double ring, with its ticks
            ZStack {
                Circle().stroke(pal.follow, lineWidth: 1.8).frame(width: 9 * ui, height: 9 * ui)
                Circle().stroke(pal.follow.opacity(0.8), lineWidth: 1.2).frame(width: 14 * ui, height: 14 * ui)
            }
        case .watched:
            Circle().stroke(pal.follow, lineWidth: 1.8).frame(width: 12 * ui, height: 12 * ui)
        case .estimate:
            KeyArrow().stroke(pal.text, style: StrokeStyle(lineWidth: 1.6, dash: [2.5, 2]))
                .frame(width: 10 * ui, height: 13 * ui)
        case .path:
            Path { p in p.move(to: CGPoint(x: 0, y: 7 * ui)); p.addLine(to: CGPoint(x: 24 * ui, y: 7 * ui)) }
                .stroke(pal.follow, style: StrokeStyle(lineWidth: 1.8, lineCap: .round, dash: [6, 5]))
        }
    }
}

/// The map's arrowhead blip, pointing up, fitted to its frame.
private struct KeyArrow: Shape {
    func path(in r: CGRect) -> Path {
        // RadarView's blip: (0,-9) (6,7) (0,3) (-6,7), on a 12 x 16 box
        func at(_ x: CGFloat, _ y: CGFloat) -> CGPoint {
            CGPoint(x: r.minX + (x + 6) / 12 * r.width, y: r.minY + (y + 9) / 16 * r.height)
        }
        var p = Path()
        p.move(to: at(0, -9)); p.addLine(to: at(6, 7)); p.addLine(to: at(0, 3)); p.addLine(to: at(-6, 7))
        p.closeSubpath()
        return p
    }
}

/// The first launch without a radar (#119): what the app shows, and what
/// asking for location means, before iOS asks. Live aircraft first, since
/// real planes overhead are the point; the demo for anyone who would
/// rather not share a location, or is somewhere without aircraft. And the
/// live map without a location at all, for which iOS is never asked (#211).
///
/// Before it, one question (#242): what the app is for. For flights it then
/// begins with adding one; Skip and "Aircraft spotting" see it as it was.
private struct WelcomeView: View {
    let page: Welcome.Page
    let pal: Palette
    let ui: CGFloat
    let answer: (Use?) -> Void
    let addFlight: () -> Void
    let live: () -> Void
    let without: () -> Void
    let demo: () -> Void
    let haveRadar: () -> Void

    var body: some View {
        ZStack {
            pal.bg.ignoresSafeArea()
            ScrollView {
                VStack(spacing: 22) {
                    switch page {
                    case .question: question
                    case .everyone:
                        opening("dot.radiowaves.left.and.right", "The aircraft flying around you",
                                "StratoScan shows the aircraft overhead on a radar, with where each one is going and how high it is.")
                        choices
                    case .flights:
                        opening("airplane", "Follow a flight", "Add a flight and it's followed while the app is open.")
                        Button(action: addFlight) { filled(Label(WatchWords.addFlight, systemImage: "plus")) }
                            .buttonStyle(.plain)
                        choices
                    }
                }
                .padding(.horizontal, 28)
                .padding(.vertical, 40)
                .frame(maxWidth: 520 * ui)
                .frame(maxWidth: .infinity)
            }
            .id(page)       // each begins at its top
        }
        // VoiceOver goes to the new page
        .onChange(of: page) { _, _ in AccessibilityNotification.ScreenChanged().post() }
    }

    private func opening(_ symbol: String, _ title: String, _ line: String) -> some View {
        Group {
            Image(systemName: symbol)
                .font(.system(size: 54 * ui, weight: .light))
                .foregroundColor(pal.mid)
                .accessibilityHidden(true)
            Text(title)
                .font(.system(size: 28 * ui, weight: .bold))
                .foregroundColor(pal.text)
                .multilineTextAlignment(.center)
            Text(line)
                .font(.system(size: 18 * ui))
                .foregroundColor(pal.text.opacity(0.85))
                .multilineTextAlignment(.center)
        }
    }

    private func filled(_ label: some View) -> some View {
        label
            .font(.system(size: 19 * ui, weight: .semibold))
            .frame(maxWidth: .infinity, minHeight: 52 * ui)
            .foregroundColor(pal.bg)
            .background(pal.mid, in: RoundedRectangle(cornerRadius: 14, style: .continuous))
    }
    private func outlined(_ label: some View) -> some View {
        label
            .font(.system(size: 19 * ui, weight: .semibold))
            .multilineTextAlignment(.center)
            .padding(.horizontal, 12)
            .frame(maxWidth: .infinity, minHeight: 52 * ui)
            .foregroundColor(pal.mid)
            .overlay(RoundedRectangle(cornerRadius: 14, style: .continuous).stroke(pal.mid, lineWidth: 1.5))
            .contentShape(Rectangle())
    }

    private var question: some View {
        Group {
            Text(Use.question)
                .font(.system(size: 28 * ui, weight: .bold))
                .foregroundColor(pal.text)
                .multilineTextAlignment(.center)
                .accessibilityAddTraits(.isHeader)
                .padding(.top, 60 * ui)
            ForEach(Use.allCases, id: \.self) { u in
                Button { answer(u) } label: { outlined(Text(u.title)) }.buttonStyle(.plain)
            }
            Button("Skip") { answer(nil) }
                .font(.system(size: 17 * ui, weight: .medium))
                .foregroundColor(pal.mid)
                .frame(minHeight: 44)
        }
    }

    /// The four ways on, each with what it means (#119, #211).
    private var choices: some View {
        Group {
            VStack(spacing: 10) {
                Button(action: live) {
                    let label = Label("See live aircraft around you", systemImage: "location.fill")
                    // one filled button to a page
                    if page == .flights { outlined(label) } else { filled(label) }
                }
                .buttonStyle(.plain)
                Text("iOS will ask to use your location. To find the aircraft near you, the app asks StratoScan's service about an area within about 30 miles of you. You can turn this off in Settings.")
                    .font(.system(size: 15 * ui))
                    .foregroundColor(pal.textDim)
                    .multilineTextAlignment(.center)
            }
            Button(action: without) { outlined(Text("Look around without my location")) }
                .buttonStyle(.plain)
            Text("Live aircraft too. The map opens on a big airport, and you can go anywhere from there.")
                .font(.system(size: 15 * ui))
                .foregroundColor(pal.textDim)
                .multilineTextAlignment(.center)
            Button(action: demo) { outlined(Text("Try the demo")) }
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
    }
}

/// "Go to a place" (#211, 2026-12-17): an airport or a city, and the map
/// there. The list is in the app and is searched on the phone: what is typed
/// goes nowhere, and neither does where the phone is.
private struct GoToView: View {
    let go: (Airport) -> Void
    @Environment(\.dismiss) private var dismiss
    @State private var query = ""
    @State private var found: [Airport] = []
    /// What `found` was found for, so "nothing" is not said before looking.
    @State private var searched = ""
    @State private var searching = true

    private var asked: String { query.trimmingCharacters(in: .whitespaces) }

    var body: some View {
        NavigationStack {
            List(found) { a in
                Button { go(a) } label: { row(a) }
                    .accessibilityLabel("\(a.name), \(Self.where_(a)), \(a.code.map(String.init).joined(separator: " "))")
                    .accessibilityHint("Moves the map there")
            }
            .overlay {
                if found.isEmpty {
                    if asked.count < 2 {
                        ContentUnavailableView("Go to an airport or a city", systemImage: "magnifyingglass",
                                               description: Text("Type a code, such as RDU, a name or a city. The search stays on this phone."))
                    } else if searched == asked {
                        // (it has none in Ukraine, for one)
                        ContentUnavailableView("Nothing found for “\(asked)”", systemImage: "magnifyingglass",
                                               description: Text("The list has the airports with airline service. Try a larger city nearby, or the airport's code."))
                    }
                }
            }
            .searchable(text: $query, isPresented: $searching, placement: .navigationBarDrawer(displayMode: .always),
                        prompt: "Airport code, name or city")
            .autocorrectionDisabled()
            .onSubmit(of: .search) { if searched == asked, let first = found.first { go(first) } }
            .navigationTitle("Go to")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } } }
        }
        .task(id: asked) {
            let text = asked
            let list = await Task.detached(priority: .userInitiated) { AirportTable.search(text) }.value
            guard !Task.isCancelled else { return }
            found = list
            searched = text
        }
    }

    private func row(_ a: Airport) -> some View {
        HStack(spacing: 12) {
            Text(a.code)
                .font(.system(.body, design: .monospaced).weight(.semibold))
                .frame(minWidth: 52, alignment: .leading)
            VStack(alignment: .leading, spacing: 2) {
                Text(a.name).foregroundColor(.primary)
                Text(Self.where_(a)).font(.caption).foregroundColor(.secondary)
            }
            Spacer(minLength: 0)
        }
        .contentShape(Rectangle())
    }

    private static func where_(_ a: Airport) -> String {
        [a.known.isEmpty ? a.city : a.known, Locale.current.localizedString(forRegionCode: a.country) ?? a.country].filter { !$0.isEmpty }.joined(separator: ", ")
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

/// The words at the bottom of the radar screen, and the color key, in
/// global coordinates (#222): the key keeps off the words.
struct FooterBoxKey: PreferenceKey {
    static var defaultValue: CGRect = .zero
    static func reduce(value: inout CGRect, nextValue: () -> CGRect) {
        let n = nextValue()
        if !n.isEmpty { value = value.isEmpty ? n : value.union(n) }
    }
}
/// The header and its chips (#222): the open key stops below them.
struct TopBoxKey: PreferenceKey {
    static var defaultValue: CGRect = .zero
    static func reduce(value: inout CGRect, nextValue: () -> CGRect) {
        let n = nextValue()
        if !n.isEmpty { value = value.isEmpty ? n : value.union(n) }
    }
}
struct ColorKeyBoxKey: PreferenceKey {
    static var defaultValue: CGRect = .zero
    static func reduce(value: inout CGRect, nextValue: () -> CGRect) {
        let n = nextValue()
        if !n.isEmpty { value = n }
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
