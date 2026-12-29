import SwiftUI
import MapLibre
import CoreLocation

/// Non-interactive background map, mirroring the web version's #mapbg +
/// initMap()/recolorLabels()/loadRunways(): "liberty" style (the "dark"
/// OpenFreeMap style turned out to be near-grayscale by design), place
/// labels flipped to light-text/dark-halo, and a runway GeoJSON layer
/// (the radar's, or Overpass's) once `runwayGeoJSON` arrives.
///
/// Darkening (the equivalent of #mapbg's CSS `filter: brightness()
/// saturate()`) is deliberately NOT done here — MLNMapView is Metal-backed,
/// and a CALayer.filters approach didn't visibly apply. It's applied where
/// this view is used instead, via SwiftUI's own .saturation()/.brightness()
/// modifiers, which work reliably regardless of the wrapped view's
/// rendering technology.
struct MapBackgroundView: UIViewRepresentable {
    let center: Coordinate
    let zoom: Double
    let runwayGeoJSON: Data?
    /// The theme: its place-name colors (dark-on-light for Daylight).
    var palette: Palette = .classic
    /// Weather (#42, #130, #134), as on the radar's screen: NOAA's
    /// quality-controlled weather radar, rain and snow only (on by default),
    /// in the US only. The Iowa Environmental Mesonet only while NOAA is down.
    var showStorms = true

    private static let styleURL = URL(string: "https://tiles.openfreemap.org/styles/liberty")!

    /// MapLibre's own requests (the map's style, tiles, glyphs and sprites,
    /// and the weather tiles) with their limits set here, not left to the
    /// library's defaults (#86, 2026-10-26): 15 s quiet, 30 s in all. Set once,
    /// before the first map is made, as MapLibre asks.
    private static let mapRequestLimits: Void = {
        let c = (MLNNetworkConfiguration.sharedManager.sessionConfiguration.copy() as? URLSessionConfiguration) ?? .default
        c.timeoutIntervalForRequest = 15
        c.timeoutIntervalForResource = 30
        MLNNetworkConfiguration.sharedManager.sessionConfiguration = c
    }()

    func makeUIView(context: Context) -> MLNMapView {
        _ = Self.mapRequestLimits
        let map = MLNMapView(frame: .zero, styleURL: Self.styleURL)
        map.setCenter(CLLocationCoordinate2D(latitude: center.lat, longitude: center.lon), zoomLevel: zoom, animated: false)
        map.isUserInteractionEnabled = false
        map.logoView.isHidden = true
        // MapLibre's ⓘ could never be tapped: the map takes no touches and
        // the radar lies over it (#120). The app writes the map's credit
        // itself instead (ContentView's mapCredit), and it opens Credits.
        map.attributionButton.isHidden = true
        map.delegate = context.coordinator
        context.coordinator.map = map
        context.coordinator.setPalette(palette)
        return map
    }

    func updateUIView(_ uiView: MLNMapView, context: Context) {
        context.coordinator.setPalette(palette)
        uiView.setCenter(CLLocationCoordinate2D(latitude: center.lat, longitude: center.lon), zoomLevel: zoom, animated: false)
        // After the move: the weather depends on what is now in view.
        context.coordinator.setWeather(storms: showStorms, at: center)
        context.coordinator.pendingRunwayGeoJSON = runwayGeoJSON
        context.coordinator.addRunwaysIfReady()
    }

    func makeCoordinator() -> Coordinator { Coordinator() }

    final class Coordinator: NSObject, MLNMapViewDelegate {
        weak var map: MLNMapView?
        var pendingRunwayGeoJSON: Data?
        private var runwaysAdded = false
        private var styleLoaded = false

        private var palette: Palette = .classic

        func setPalette(_ p: Palette) {
            guard p != palette else { return }
            palette = p
            if styleLoaded, let style = map?.style { recolorLabels(style) }
        }

        // ---- weather (#42, #130, #134): NOAA's radar, as on the radar's screen
        /// The main source: the National Weather Service's base reflectivity,
        /// MRMS, quality controlled at 1 km, drawn by its WMS for each tile's
        /// own EPSG:3857 box (MapLibre fills `{bbox-epsg-3857}`). NOAA first
        /// because its quality control removes clear-air speckle (birds,
        /// insects, dust, ground clutter), so the map shows rain and snow
        /// only (owner's choice 2026-12-12, #134). It covers every area in
        /// WeatherRadar's table and is redrawn every 10 minutes.
        static let nwsTiles = "https://mapservices.weather.noaa.gov/eventdriven/services/radar/radar_base_reflectivity/MapServer/WMSServer?service=WMS&request=GetMap&version=1.3.0&layers=0&styles=&crs=EPSG:3857&bbox={bbox-epsg-3857}&width=256&height=256&format=image/png&transparent=true"
        /// NOAA's data is 1 km, so past zoom 8 the map stretches its tiles.
        static let nwsMaxZoom = 8.0
        /// Only while NOAA's tiles fail: the Iowa Environmental Mesonet's
        /// NEXRAD n0q composite (NOAA data, public domain). It is not quality
        /// controlled, so with no rain it shows speckle; better than nothing
        /// while NOAA is down. Its `/cache/` tiles carry a 5-minute max-age.
        static let iemTiles = "https://mesonet.agron.iastate.edu/cache/tile.py/1.0.0/nexrad-n0q-900913/{z}/{x}/{y}.png"
        /// The n0q composite is about 1 km a pixel, so past zoom 10 the map
        /// stretches IEM's tiles rather than asking for more.
        static let iemMaxZoom = 10.0
        /// The layer's opacity: strong enough for the colors to read on the
        /// dark map.
        static let stormOpacity = 0.75
        private var storms = true, centre: Coordinate?
        private var stormURL: String?
        private var stormsCheckedBucket = -1
        /// While NOAA has failed, IEM draws until this bucket, and then NOAA
        /// is asked again (6 buckets: 30 minutes).
        private var iemUntilBucket = -1

        func setWeather(storms: Bool, at centre: Coordinate) {
            self.storms = storms
            self.centre = centre
            applyWeather()
        }

        /// Called on every update; does work only when something is due: a new
        /// five-minute bucket (often enough for NOAA's 10 minutes), or the last
        /// of the US leaving the view, or the first of it coming back (#279:
        /// what is in view decides, not the view's middle).
        private func applyWeather() {
            guard styleLoaded, let style = map?.style else { return }
            guard storms, let c = centre else {
                remove("storms", from: style)
                stormURL = nil
                stormsCheckedBucket = -1
                return
            }
            guard let covered = coveredInView(centre: c) else {
                remove("storms", from: style)
                stormURL = nil
                stormsCheckedBucket = -1
                WeatherRadar.setSource(.outside)
                return
            }
            let bucket = WeatherRadar.bucket()
            if bucket != stormsCheckedBucket {
                stormsCheckedBucket = bucket
                let askNOAA = bucket >= iemUntilBucket
                Task { await refreshStorms(bucket: bucket, near: covered, askNOAA: askNOAA) }
            }
        }

        /// The covered place in view nearest the middle, nil when the weather
        /// radar covers nothing in view. Before the map has a size there is no
        /// view yet, and its middle stands for it.
        private func coveredInView(centre c: Coordinate) -> Coordinate? {
            guard let map, !map.bounds.isEmpty else {
                return WeatherRadar.covers(lat: c.lat, lon: c.lon) ? c : nil
            }
            let b = map.visibleCoordinateBounds
            return WeatherRadar.nearestCovered(to: c, south: b.sw.latitude, north: b.ne.latitude,
                                               west: b.sw.longitude, east: b.ne.longitude)
        }

        /// Asks NOAA for the tile under `c`, a covered place in view; if it answers with a picture
        /// the map draws NOAA's tiles. If it fails, IEM's draw for the next 30
        /// minutes, and then NOAA is asked again. A fresh `t` each five minutes
        /// (one URL for every phone in that bucket) makes MapLibre load the new
        /// picture instead of keeping the tiles it has; the layer is rebuilt,
        /// not re-pointed, so the old tiles' memory is freed.
        private func refreshStorms(bucket: Int, near c: Coordinate, askNOAA: Bool) async {
            let useNOAA = askNOAA ? await WeatherRadar.noaaAnswers(near: c) : false
            let url = useNOAA ? "\(Self.nwsTiles)&t=\(bucket)" : "\(Self.iemTiles)?t=\(bucket)"
            await MainActor.run {
                // A check cut off because the app left the screen (iOS
                // suspends its network) says nothing about NOAA: keep what is
                // drawn and ask again on the next update, with no IEM hold.
                if askNOAA && !useNOAA && UIApplication.shared.applicationState != .active {
                    if self.stormsCheckedBucket == bucket { self.stormsCheckedBucket = -1 }
                    return
                }
                if askNOAA && !useNOAA {
                    self.iemUntilBucket = bucket + WeatherRadar.fallbackBuckets
                }
                guard self.storms, self.stormsCheckedBucket == bucket, let style = self.map?.style else { return }
                WeatherRadar.setSource(useNOAA ? .nws : .iem)
                guard url != self.stormURL else { return }
                self.stormURL = url
                self.addRaster("storms", url: url, opacity: Self.stormOpacity,
                               maxZoom: useNOAA ? Self.nwsMaxZoom : Self.iemMaxZoom, to: style)
            }
        }

        private func addRaster(_ id: String, url: String, opacity: Double, maxZoom: Double, to style: MLNStyle) {
            remove(id, from: style)
            let source = MLNRasterTileSource(identifier: id, tileURLTemplates: [url],
                                             options: [.tileSize: 256, .maximumZoomLevel: maxZoom])
            style.addSource(source)
            let layer = MLNRasterStyleLayer(identifier: id, source: source)
            layer.rasterOpacity = NSExpression(forConstantValue: opacity)
            style.addLayer(layer)
        }

        private func remove(_ id: String, from style: MLNStyle) {
            if let l = style.layer(withIdentifier: id) { style.removeLayer(l) }
            if let s = style.source(withIdentifier: id) { style.removeSource(s) }
        }

        func mapView(_ mapView: MLNMapView, didFinishLoading style: MLNStyle) {
            styleLoaded = true
            recolorLabels(style)
            applyWeather()
            addRunwaysIfReady()
        }

        /// "liberty" is styled for a light background (black text, white
        /// halo). On the darkened maps place names flip to light-on-dark so
        /// they stay legible; Daylight keeps them dark-on-light (the kiosk's
        /// recolorLabels, per theme).
        private func recolorLabels(_ style: MLNStyle) {
            let labelLayerIDs = ["label_city_capital", "label_city", "label_town", "label_village", "label_other"]
            for id in labelLayerIDs {
                guard let layer = style.layer(withIdentifier: id) as? MLNSymbolStyleLayer else { continue }
                layer.textColor = NSExpression(forConstantValue: UIColor(palette.mapLabel))
                layer.textHaloColor = NSExpression(forConstantValue: UIColor(palette.mapHalo))
            }
            if let water = style.layer(withIdentifier: "water_name_point_label") as? MLNSymbolStyleLayer {
                water.textColor = NSExpression(forConstantValue: UIColor(palette.mapWater))
                water.textHaloColor = NSExpression(forConstantValue: UIColor(palette.mapHalo))
            }
        }

        func addRunwaysIfReady() {
            guard styleLoaded, !runwaysAdded, let data = pendingRunwayGeoJSON, let map, let style = map.style else { return }
            guard let shape = try? MLNShape(data: data, encoding: String.Encoding.utf8.rawValue) else { return }
            let source = MLNShapeSource(identifier: "runways", shape: shape, options: nil)
            style.addSource(source)

            let taxiway = MLNLineStyleLayer(identifier: "runways-taxiway", source: source)
            taxiway.predicate = NSPredicate(format: "aeroway == %@", "taxiway")
            taxiway.lineColor = NSExpression(forConstantValue: UIColor(Color(hex: "#5a6469")))
            taxiway.lineWidth = NSExpression(forConstantValue: 1.2)
            style.addLayer(taxiway)

            let runway = MLNLineStyleLayer(identifier: "runways-runway", source: source)
            runway.predicate = NSPredicate(format: "aeroway == %@", "runway")
            runway.lineColor = NSExpression(forConstantValue: UIColor(Color(hex: "#c7d0d3")))
            runway.lineWidth = NSExpression(forConstantValue: 2.5)
            style.addLayer(runway)

            runwaysAdded = true
        }
    }
}

/// The weather radar's coverage and source (#130, #134). NOAA's NEXRAD covers
/// the US: the lower 48, Alaska, Hawaii, Puerto Rico and Guam. NOAA's
/// quality-controlled map covers all of them, so it draws everywhere the
/// radar covers and IEM only while NOAA fails. Elsewhere the map has no
/// weather layer, and Settings says why.
enum WeatherRadar {
    /// `nws` (NOAA, the main source again since #134) keeps the stored value
    /// it had when NOAA's WMS was first the main source.
    enum Source: String { case iem, nws = "noaa", outside }
    /// Which source the map last drew, for the credit line and Settings.
    static let sourceKey = "stratoscan.weatherSource"

    /// (south, north, west, east), in degrees.
    private static let areas: [(Double, Double, Double, Double)] = [
        (23.5, 50.5, -126.0, -65.0),   // the lower 48
        (50.5, 72.0, -180.0, -129.0),  // Alaska
        (51.0, 55.0, 172.0, 180.0),    // the western Aleutians
        (18.5, 22.8, -161.0, -154.5),  // Hawaii
        (17.5, 18.8, -68.0, -64.5),    // Puerto Rico and the Virgin Islands
        (13.0, 15.5, 144.4, 146.0),    // Guam and the Northern Marianas
    ]

    static func covers(lat: Double, lon: Double) -> Bool {
        areas.contains { lat >= $0.0 && lat <= $0.1 && lon >= $0.2 && lon <= $0.3 }
    }

    /// The covered place nearest `c` inside a view, or nil when the view holds
    /// none (#279). A view over the 180° line has a west or east past ±180, or
    /// a west greater than its east, so each area is also looked for a whole
    /// turn either side.
    static func nearestCovered(to c: Coordinate, south: Double, north: Double, west: Double, east: Double) -> Coordinate? {
        let east = east < west ? east + 360 : east
        var best: (Double, Coordinate)?
        for a in areas {
            for turn in [-360.0, 0, 360] {
                let s = max(a.0, south), n = min(a.1, north)
                let w = max(a.2 + turn, west), e = min(a.3 + turn, east)
                guard s < n, w < e else { continue }
                // The view's middle may be a turn away from its edges.
                for lon in [c.lon - 360, c.lon, c.lon + 360] {
                    let p = Coordinate(lat: min(max(c.lat, s), n), lon: min(max(lon, w), e))
                    let far = hypot(p.lat - c.lat, p.lon - lon)
                    if best == nil || far < best!.0 { best = (far, Coordinate(lat: p.lat, lon: p.lon - turn)) }
                }
            }
        }
        return best?.1
    }

    /// The five-minute bucket that makes each refresh a fresh URL.
    static func bucket(_ now: Date = Date()) -> Int { Int(now.timeIntervalSince1970) / 300 }

    /// How long IEM draws after NOAA fails before NOAA is asked again: 30 minutes.
    static let fallbackBuckets = 6

    /// A Web Mercator tile's box in EPSG:3857 metres: minX,minY,maxX,maxY.
    static func bbox3857(z: Int, x: Int, y: Int) -> String {
        let half = 20037508.342789244, size = 2 * half / Double(1 << z)
        let minX = -half + Double(x) * size, maxY = half - Double(y) * size
        return String(format: "%.3f,%.3f,%.3f,%.3f", minX, maxY - size, minX + size, maxY)
    }

    /// Whether NOAA gives a picture for the zoom-6 tile under `c`. An empty
    /// (clear) tile is still a picture; a WMS error comes back as XML, not
    /// an image, so it counts as failing.
    static func noaaAnswers(near c: Coordinate) async -> Bool {
        let z = 6, n = Double(1 << z)
        let lat = max(-85.0, min(85.0, c.lat)) * .pi / 180
        let x = Int((c.lon + 180) / 360 * n), y = Int((1 - log(tan(lat) + 1 / cos(lat)) / .pi) / 2 * n)
        let last = (1 << z) - 1
        let tile = MapBackgroundView.Coordinator.nwsTiles
            .replacingOccurrences(of: "{bbox-epsg-3857}",
                                  with: bbox3857(z: z, x: min(max(x, 0), last), y: min(max(y, 0), last)))
        guard let url = URL(string: tile + "&t=\(bucket())"),
              let (data, response) = try? await URLSession.bounded.data(for: URLRequest(url: url, timeoutInterval: 10)),
              let http = response as? HTTPURLResponse, http.statusCode == 200,
              (http.value(forHTTPHeaderField: "Content-Type") ?? "").hasPrefix("image/"),
              !data.isEmpty else { return false }
        return true
    }

    /// Kept for the credit line and Settings; written after the view update,
    /// not during it, and only when it changes.
    static func setSource(_ s: Source) {
        DispatchQueue.main.async {
            if UserDefaults.standard.string(forKey: sourceKey) != s.rawValue {
                UserDefaults.standard.set(s.rawValue, forKey: sourceKey)
            }
        }
    }
}
