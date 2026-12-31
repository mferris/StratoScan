import SwiftUI

/// Details for one aircraft, opened by tapping it on the radar. Refreshes
/// every second from the live plane state, like the kiosk's detail panel.
struct AircraftDetailView: View {
    @ObservedObject private var logos = AirlineLogoStore.shared
    @ObservedObject var viewModel: RadarViewModel
    @ObservedObject var location: PhoneLocation
    let hex: String
    /// "Find in the sky": opens Sky view on this aircraft (from the radar only).
    var findInSky: (() -> Void)? = nil
    @State private var photo: Photo?
    @State private var photoImage: UIImage?
    /// The type photo's picture once asked for: `image` nil when it did not
    /// come, and the outline is drawn instead (#216).
    @State private var typeShot: TypeShot?
    struct TypeShot { let url: String; let image: UIImage? }
    /// Where these details are shown, on the radar's screen: the side panel
    /// (true) or a sheet (false); nil elsewhere (Sky view). See
    /// RadarViewModel.detailsInPanel.
    var inPanel: Bool? = nil
    private var compassHere: RadarViewModel.CompassOpen { .init(hex: hex, onRadar: inPanel != nil) }
    @Environment(\.dismiss) private var dismiss

    struct Photo: Decodable {
        let found: Bool
        let thumb: String?
        let thumbLarge: String?
        let photographer: String?
        let link: String?
    }

    var body: some View {
        TimelineView(.periodic(from: .now, by: 1)) { _ in
            let p = viewModel.plane(hex)
            ScrollView {
                // The kiosk's detail panel, field for field and in its order
                // (#77, docs/aircraft-fields.md): photo, callsign, operator,
                // type · registration, owner, then the figures; the route is
                // moved up under the callsign (#267). The buttons are the
                // phone's own.
                VStack(alignment: .leading, spacing: 16) {
                    photoView(p)
                    header(p)
                    actions(p)
                    // Said, or the missing button looks like a fault. One
                    // already followed still has its button.
                    if viewModel.isHidden(hex), viewModel.followHex != hex {
                        Text(WatchWords.cantBeFollowed).font(.footnote).foregroundColor(.secondary)
                    }
                    // "Track this flight" and "Alert me when it's near" (#163,
                    // #179): never for a hidden aircraft.
                    if let p, !viewModel.isHidden(hex) { WatchDetailActions(viewModel: viewModel, plane: p) }
                    if let p {
                        grid(p)
                    } else {
                        Text("Out of range now.").foregroundColor(.secondary)
                    }
                    footer(p)
                }
                .padding(20)
            }
        }
        .task(id: hex) { await loadPhoto() }
        #if !PUBLIC_BUILD
        .task { await NotablePeople.shared.load() }
        #endif
        .sheet(isPresented: Binding(
            get: { viewModel.compass == compassHere },
            set: { shown in
                if shown { viewModel.compass = compassHere; return }
                // Closed because a fold moved these details elsewhere: the
                // Compass reopens there, so leave it open (#101).
                if let inPanel, inPanel != viewModel.detailsInPanel { return }
                if viewModel.compass == compassHere { viewModel.compass = nil }
            })) {
            CompassView(viewModel: viewModel, location: location, hex: hex)
                // dark inside too: over the side panel, which sets its own
                // scheme, the text came out dark on the dark sheet (#101)
                .environment(\.colorScheme, .dark)
                .preferredColorScheme(.dark)
        }
    }

    @ViewBuilder private func actions(_ p: PlaneState?) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            // Not one only seen around the phone (Sky view's own list).
            // While it is being looked for it may be in neither, and can
            // still be let go (#147).
            // Never offered for an aircraft whose operator asked not to be
            // tracked (#152); one already followed can still be let go.
            if !viewModel.isHidden(hex) || viewModel.followHex == hex,
               viewModel.planes[hex] != nil || viewModel.viewNetwork[hex] != nil || viewModel.followHex == hex {
                // Keep this aircraft in the middle of the radar and map,
                // zoomed in, to see exactly where it is (roadmap 2.9), beyond
                // the radar's range too, from the network's picture (#147).
                // Closing the details leaves the follow as it is: the
                // aircraft stays marked and followed while the map is zoomed
                // and moved, and the chip at the top ends it (#147 follow-up,
                // 2026-12-17).
                LineButton(viewModel.followHex == hex ? "Stop following" : "Follow on map", line: "Just for now, on this screen") {
                    if viewModel.followHex == hex {
                        viewModel.stopFollowing()
                    } else {
                        viewModel.follow(hex)
                        if viewModel.rangeNm > 5 { viewModel.setRange(5) }
                        dismiss()
                    }
                }
            }
            if p != nil {
                // Side by side where they fit; large text has one above the other.
                ViewThatFits(in: .horizontal) {
                    HStack(spacing: 8) { looks }
                    VStack(alignment: .leading, spacing: 8) { looks }
                }
            }
        }
    }

    @ViewBuilder private var looks: some View {
        // Point the phone at it (roadmap 3.4).
        Button { viewModel.compass = compassHere } label: { Text("Compass").frame(minHeight: 30) }
            .buttonStyle(.bordered)
        if let findInSky {
            Button { findInSky() } label: { Label("Find in the sky", systemImage: "binoculars").frame(minHeight: 30) }
                .buttonStyle(.bordered)
        }
    }

    private func header(_ p: PlaneState?) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(p?.cs ?? hex.uppercased())
                .font(.system(size: 28, weight: .semibold, design: .monospaced))
                .foregroundColor(p?.color ?? .primary)
            if let p {
                // Above the rest: these open at half height, under a photo,
                // and further down it was out of sight (#267).
                routeView(p)
                // The operator as a badge, as on the tag and the kiosk.
                HStack(spacing: 5) {
                    if let mark = logos.mark(for: p.airlineIcao) {
                        Image(uiImage: mark).resizable().scaledToFit().frame(width: 16, height: 16)
                            .background(Color.white, in: RoundedRectangle(cornerRadius: 3))
                    }
                    Text(p.airlineLabel).font(.system(.caption, design: .monospaced).weight(.bold)).foregroundColor(.white)
                }
                .padding(.horizontal, 6).padding(.vertical, 3)
                .background(p.badgeColor, in: RoundedRectangle(cornerRadius: 3))
                Text([p.typeLabel ?? "Unknown type", p.reg].compactMap { $0 }.joined(separator: " · "))
                    .foregroundColor(.secondary)
                if let o = p.owner {
                    Text("Registered to \(o.name)\(o.country.map { " (\($0))" } ?? "")")
                        .font(.caption).foregroundColor(.secondary)
                }
                if p.isNetwork {
                    // Said plainly: this came from the network, not the antenna.
                    // The data's license (CC BY-SA 4.0) asks for this credit.
                    let credit = NetworkCredit.current
                    Text((viewModel.isNotHeard(p)
                          ? "Reported by \(credit.name), not heard by this radar. " : "Reported by \(credit.name). ") + credit.credit + ".")
                        .font(.caption).foregroundColor(.orange)
                }
            }
        }
    }

    /// Where the flight is from and to, on a line each. A route of several
    /// stops, with no telling which leg is flown, stays on one line.
    @ViewBuilder private func routeView(_ p: PlaneState) -> some View {
        if let r = viewModel.routeClient.route(for: p) {
            let color = r.plausible ? Color.primary : Palette.current.bad
            if r.ends.count == 2 {
                Grid(alignment: .leadingFirstTextBaseline, horizontalSpacing: 8, verticalSpacing: 2) {
                    ForEach([("From", r.ends[0]), ("To", r.ends[1])], id: \.0) { label, place in
                        GridRow {
                            Text(label).font(.caption).foregroundColor(.secondary)
                            Text(place).font(.callout.weight(.semibold)).foregroundColor(color)
                        }
                    }
                }
                .accessibilityElement(children: .combine)
                if !r.plausible { Text("(unconfirmed)").font(.caption).foregroundColor(color) }
            } else {
                Text(r.detail).font(.callout).foregroundColor(color)
            }
        } else if viewModel.routeClient.routeUnknown(for: p) || (p.fromFeed && p.airlineIcao != nil) {
            // Looked up, by the phone or the radar, and there is none.
            Text("Route unknown").font(.callout).foregroundColor(.secondary)
        }
    }

    /// The photo of this aircraft from planespotters.net; else, when there is
    /// none, a picture of its type from the shared table, marked as the type
    /// and never this aircraft, with its credit; else an outline drawn for its
    /// kind (#216). The same rules, pictures and credit as on the radar's
    /// screen, with or without a paired radar: an aircraft from the network
    /// has its type code and category, which is enough for both.
    @ViewBuilder private func photoView(_ p: PlaneState?) -> some View {
        let entry = AircraftArt.shared.typePhoto(code: p?.typeCode)
        // asked for only once planespotters has none
        let wanted = photo.map { !$0.found } == true ? entry : nil
        Group {
            if let photo, photo.found {
                spottersPhoto(photo)
            } else if photo != nil {
                if let entry, !(typeShot?.url == entry.thumb && typeShot?.image == nil) {
                    typePhotoView(entry, image: typeShot?.url == entry.thumb ? typeShot?.image : nil)
                } else {
                    outlineView(p)
                }
            }
        }
        .task(id: wanted?.thumb) { await loadTypePhoto(wanted) }
    }

    private func spottersPhoto(_ photo: Photo) -> some View {
        let picture = Group {
            if let photoImage {
                Image(uiImage: photoImage).resizable().scaledToFit()
            } else {
                Color.gray.opacity(0.15).frame(height: 180)
            }
        }
        .clipShape(RoundedRectangle(cornerRadius: 8))
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("Photo of this aircraft by \(photo.photographer ?? "an unknown photographer"), from planespotters.net.")
        .accessibilityAddTraits(.isImage)
        return VStack(alignment: .leading, spacing: 4) {
            // planespotters.net requires the credit, and that the photo and
            // the credit both link to the photo's page.
            if let link = photo.link.flatMap(URL.init(string:)) {
                Link(destination: link) { picture }
                Link("© \(photo.photographer ?? "Unknown") · planespotters.net", destination: link)
                    .font(.caption)
            } else {
                picture
                Text("© \(photo.photographer ?? "Unknown") · planespotters.net").font(.caption)
            }
        }
    }

    /// A Wikimedia Commons picture of the type, shown whole (never cropped),
    /// badged and credited as the type, not this aircraft. The credit links
    /// to the file's page, which carries the full licence and author; the
    /// licence is a second link, to the licence's own page.
    private func typePhotoView(_ e: AircraftArt.TypePhoto, image: UIImage?) -> some View {
        let credit = "\(e.title) · type photo, not this aircraft · Photo: \(e.artist) · Wikimedia Commons"
        return VStack(alignment: .leading, spacing: 4) {
            ZStack(alignment: .topLeading) {
                if let image {
                    Image(uiImage: image).resizable().scaledToFit()
                } else {
                    Color.gray.opacity(0.15).frame(height: 180)
                }
                Text("Type photo")
                    .font(.caption2.weight(.semibold)).foregroundColor(.white)
                    .padding(.horizontal, 6).padding(.vertical, 3)
                    .background(Color.black.opacity(0.65), in: RoundedRectangle(cornerRadius: 4))
                    .padding(6)
            }
            .clipShape(RoundedRectangle(cornerRadius: 8))
            .accessibilityElement(children: .ignore)
            .accessibilityLabel("Type photo of \(Self.article(e.title)) \(e.title), not this aircraft. Photo by \(e.artist), \(e.licenceWords).")
            .accessibilityAddTraits(.isImage)
            if let page = URL(string: e.page) {
                Link(credit, destination: page).font(.caption)
            } else {
                Text(credit).font(.caption)
            }
            if let licence = e.licenceLink {
                Link(e.licenceWords, destination: licence).font(.caption)
            } else {
                Text(e.licenceWords).font(.caption)
            }
        }
    }

    /// No photo of it or of its type: the outline of its kind, the
    /// project's own drawing, on the radar's rings, said to be a drawing.
    private func outlineView(_ p: PlaneState?) -> some View {
        let kind = p?.markKind ?? .unknown
        let outline = AircraftArt.shared.outline(kind)
        let kindLabel = outline?.label ?? "Aircraft of unknown kind"
        let steps = outline.flatMap { AircraftArt.steps($0.path) }
        let said = kindLabel.prefix(1).lowercased() + kindLabel.dropFirst()
        return ZStack {
            RoundedRectangle(cornerRadius: 8).fill(Color(white: 0.07))
            ForEach([90.0, 55.0, 20.0], id: \.self) { r in
                Circle().stroke(Palette.current.ring, lineWidth: 1).frame(width: r * 2 * 0.8, height: r * 2 * 0.8)
            }
            if let steps {
                // nonzero fill: overlapping parts of one outline go the same way round
                OutlineShape(steps: steps).fill(Palette.current.textDim).frame(width: 104, height: 104)
            } else {
                Image(systemName: "airplane").font(.system(size: 40)).foregroundColor(Palette.current.textDim)
            }
            VStack {
                Spacer()
                Text("\(p?.typeLabel ?? kindLabel) · drawing (no photo)").font(.caption).foregroundColor(.secondary).padding(6)
            }
        }
        .frame(height: 180)
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("Drawing of \(Self.article(said)) \(said). No photo of this aircraft or its type.")
        .accessibilityAddTraits(.isImage)
    }

    /// "a" or "an", by the word's first letter, for the spoken labels.
    static func article(_ s: String) -> String {
        guard let c = s.first.map({ Character($0.lowercased()) }) else { return "a" }
        return "aeiou".contains(c) ? "an" : "a"
    }

    /// The kiosk's figures, in its order and with its labels and formats.
    private func grid(_ p: PlaneState) -> some View {
        var rows: [(String, String)] = [
            ("Altitude", PlaneState.altLabel(p.alt)),
            ("Speed", p.speed.map { "\(Int($0.rounded())) kt" } ?? "—"),
            ("Heading", p.realHdg.map { "\(Int($0.rounded()) % 360)°" } ?? "—"),
            ("Vert. rate", Self.vrateLabel(p.vrate)),
            ("Squawk", p.squawk ?? "—"),
            // from the radar, or the phone; with neither, from nowhere worth
            // saying (#211): it was measured from the middle of the map
            ("Distance", viewModel.withoutLocation ? "—" : String(format: "%.1f nm · %d°", p.targetRange, Int(p.targetBearing.rounded()) % 360)),
        ]
        if let b = p.band {
            rows.append(("Heard on", b == "1090" ? "1090 MHz" : b == "978" ? "978 MHz (UAT)" : "978 MHz, re-sent on 1090"))
        }
        // Nothing notable is said of a hidden aircraft (#152), whatever the
        // radar's feed says: a radar older than the flags still sends a
        // reason for one the network has marked.
        if let r = p.rare, !viewModel.isHidden(p.hex) {
            // A well-known person's name only at home, from the radar's own
            // list (never on its public address), as on the kiosk.
            // In a public build nobody is named, only the category (#125).
            #if PUBLIC_BUILD
            let who: String? = nil
            #else
            let who = r.operatorName ?? (r.kind == "notable" ? NotablePeople.shared.name(for: p.hex) : nil)
            #endif
            var why = who.map { "\(r.label) · \($0)" } ?? r.label
            // Its group (#155), on a line of its own, unless that only says
            // the same again. A private category has none.
            if let g = NotableGroups.shared.group(rare: r, notable: p.notable)?.label, g != r.label {
                why += "\n" + g
            }
            rows.append(("Notable", why))
        }
        if let s = p.sightings {
            rows.append(("Sightings", "\(s.total)"))
            if let n = s.nearby { rows.append(("Within 2 mi", "\(n)")) }
        }
        return VStack(spacing: 10) {
            ForEach(rows, id: \.0) { row in
                HStack {
                    Text(row.0).foregroundColor(.secondary)
                    Spacer()
                    Text(row.1).font(.system(.body, design: .monospaced)).multilineTextAlignment(.trailing)
                }
            }
        }
    }

    @ViewBuilder private func footer(_ p: PlaneState?) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Text("ICAO \(hex.uppercased())")
                .font(.system(.caption, design: .monospaced)).foregroundColor(.secondary)
            if p?.rare?.kind == "notable", !viewModel.isHidden(hex) {
                Text("Notable list: plane-alert-db (ODbL)").font(.caption2).foregroundColor(.secondary)
            }
        }
    }

    /// The kiosk's vrateLabel (index.html).
    static func vrateLabel(_ v: Double?) -> String {
        guard let v else { return "—" }
        if abs(v) < 100 { return "Level" }
        return (v > 0 ? "↑ " : "↓ ") + "\(Int(abs(v.rounded()))) ft/min"
    }

    /// planespotters.net's photo API, asked by the phone itself with the
    /// descriptive User-Agent their terms require of a device (2026-10-09),
    /// never through the radar: their terms forbid re-exposing their data
    /// through another API. The image then loads from their CDN unchanged,
    /// and the credit links to the photo's page. One answer per aircraft is
    /// kept for a day, their stated maximum.
    private static var cache: [String: (at: Date, photo: Photo)] = [:]
    private func loadPhoto() async {
        photoImage = nil
        if let hit = Self.cache[hex], Date().timeIntervalSince(hit.at) < 24 * 3600 {
            photo = hit.photo
        } else {
            guard let url = URL(string: "https://api.planespotters.net/pub/photos/hex/\(hex)") else { return }
            var req = URLRequest(url: url, timeoutInterval: 8)
            req.setValue(Self.userAgent, forHTTPHeaderField: "User-Agent")
            guard let (data, resp) = try? await URLSession.bounded.data(for: req),
                  (resp as? HTTPURLResponse)?.statusCode == 200,
                  let answer = try? JSONDecoder().decode(Answer.self, from: data) else {
                // No answer: the type photo or the outline, as when it has
                // none, but not kept, so the next look asks again.
                if !Task.isCancelled { photo = Photo(found: false, thumb: nil, thumbLarge: nil, photographer: nil, link: nil) }
                return
            }
            let p = answer.photos?.first
            let got = Photo(found: p != nil, thumb: p?.thumbnail?.src, thumbLarge: p?.thumbnail_large?.src,
                            photographer: p?.photographer, link: p?.link)
            Self.cache[hex] = (Date(), got)
            photo = got
        }
        // The picture itself, with a time limit (#86, 2026-10-26): AsyncImage
        // has none of its own, and the gray box could wait a minute on the
        // CDN. One that doesn't come is the "No photo available" box.
        guard let p = photo, p.found else { return }
        if let s = p.thumbLarge ?? p.thumb, let url = URL(string: s),
           let (data, resp) = try? await URLSession.bounded.data(for: URLRequest(url: url, timeoutInterval: 10)),
           (resp as? HTTPURLResponse)?.statusCode == 200, let img = UIImage(data: data) {
            photoImage = img
        } else if !Task.isCancelled {
            photo = Photo(found: false, thumb: nil, thumbLarge: nil, photographer: nil, link: nil)
        }
    }
    /// A type photo's picture, from Wikimedia's servers with the descriptive
    /// User-Agent their policy asks for: kept in memory while the app runs,
    /// and in the shared URL cache, so each picture is fetched about once
    /// (Commons allows hotlinking, not repeated fetching).
    private static var typeImages: [String: UIImage] = [:]
    private static let userAgent = "StratoScan/1.0 (iOS app; +https://github.com/mferris/StratoScan)"
    private func loadTypePhoto(_ e: AircraftArt.TypePhoto?) async {
        guard let e, let url = URL(string: e.thumb), typeShot?.url != e.thumb else { return }
        if let img = Self.typeImages[e.thumb] { typeShot = TypeShot(url: e.thumb, image: img); return }
        var req = URLRequest(url: url, cachePolicy: .returnCacheDataElseLoad, timeoutInterval: 10)
        req.setValue(Self.userAgent, forHTTPHeaderField: "User-Agent")
        if let (data, resp) = try? await URLSession.bounded.data(for: req),
           (resp as? HTTPURLResponse)?.statusCode == 200, let img = UIImage(data: data) {
            if Self.typeImages.count >= 64 { Self.typeImages.removeAll() }
            Self.typeImages[e.thumb] = img
            typeShot = TypeShot(url: e.thumb, image: img)
        } else if !Task.isCancelled {
            typeShot = TypeShot(url: e.thumb, image: nil)
        }
    }

    private struct Answer: Decodable {
        struct Src: Decodable { let src: String? }
        struct Item: Decodable { let thumbnail: Src?; let thumbnail_large: Src?; let link: String?; let photographer: String? }
        let photos: [Item]?
    }
}

#if !PUBLIC_BUILD
/// Well-known people's names for their aircraft, from the radar's own list
/// (/data/notable-people.json), which only its home address serves: the
/// public address refuses it, so away from home there are none, exactly as on
/// the kiosk's public page (#77). Asked once, and again ten minutes after a
/// miss.
@MainActor
final class NotablePeople {
    static let shared = NotablePeople()
    private var names: [String: String] = [:]
    private var askedAt: Date?

    func name(for hex: String) -> String? { names[hex.lowercased()] }

    func load() async {
        if !names.isEmpty { return }
        if let t = askedAt, Date().timeIntervalSince(t) < 600 { return }
        askedAt = Date()
        struct Doc: Decodable { let names: [String: String]? }
        let base = await Endpoint.shared.resolve()
        guard let url = URL(string: base.trimmingCharacters(in: CharacterSet(charactersIn: "/")) + "/data/notable-people.json"),
              let (data, resp) = try? await URLSession.radar.data(for: URLRequest(url: url, timeoutInterval: 6)),
              (resp as? HTTPURLResponse)?.statusCode == 200,
              let doc = try? JSONDecoder().decode(Doc.self, from: data) else { return }
        names = (doc.names ?? [:]).reduce(into: [:]) { $0[$1.key.lowercased()] = $1.value }
    }
}
#endif

/// An outline from the shared table drawn as a shape, its 64 x 64 box fitted
/// to the space given and centred.
struct OutlineShape: Shape {
    let steps: [AircraftArt.Step]

    func path(in rect: CGRect) -> Path {
        let k = min(rect.width, rect.height) / 64
        let ox = rect.midX - 32 * k, oy = rect.midY - 32 * k
        func pt(_ x: Double, _ y: Double) -> CGPoint { CGPoint(x: ox + x * k, y: oy + y * k) }
        var path = Path()
        for s in steps {
            switch s {
            case .move(let x, let y): path.move(to: pt(x, y))
            case .line(let x, let y): path.addLine(to: pt(x, y))
            case .quad(let cx, let cy, let x, let y): path.addQuadCurve(to: pt(x, y), control: pt(cx, cy))
            case .curve(let ax, let ay, let bx, let by, let x, let y):
                path.addCurve(to: pt(x, y), control1: pt(ax, ay), control2: pt(bx, by))
            case .close: path.closeSubpath()
            }
        }
        return path
    }
}

extension AircraftArt {
    /// The copy built into the app, read once.
    static let shared: AircraftArt = NSDataAsset(name: "AircraftArt").flatMap { parse($0.data) } ?? .empty
}
