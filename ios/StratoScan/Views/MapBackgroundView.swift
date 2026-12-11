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
    /// Weather (#42, #130), as on the radar's screen: NOAA's NEXRAD radar
    /// through the Iowa Environmental Mesonet (on by default), in the US only.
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
        context.coordinator.setWeather(storms: showStorms, at: center)
        uiView.setCenter(CLLocationCoordinate2D(latitude: center.lat, longitude: center.lon), zoomLevel: zoom, animated: false)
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

        // ---- weather (#42, #130): NOAA's NEXRAD radar, as on the radar's screen
        /// The main source: the Iowa Environmental Mesonet's NEXRAD n0q
        /// composite (NOAA data, public domain), the sharpest picture with the
        /// classic radar colors. Its `/cache/` tiles carry a 5-minute
        /// max-age; the mosaic is redrawn every 5 minutes.
        static let iemTiles = "https://mesonet.agron.iastate.edu/cache/tile.py/1.0.0/nexrad-n0q-900913/{z}/{x}/{y}.png"
        /// The n0q composite is about 1 km a pixel, so past zoom 10 the map
        /// stretches IEM's tiles rather than asking for more.
        static let iemMaxZoom = 10.0
        /// Only while IEM's tiles fail: the National Weather Service's base
        /// reflectivity, drawn by its WMS for each tile's own EPSG:3857 box
        /// (MapLibre fills `{bbox-epsg-3857}`).
        static let nwsTiles = "https://mapservices.weather.noaa.gov/eventdriven/services/radar/radar_base_reflectivity/MapServer/WMSServer?service=WMS&request=GetMap&version=1.3.0&layers=0&styles=&crs=EPSG:3857&bbox={bbox-epsg-3857}&width=256&height=256&format=image/png&transparent=true"
        static let nwsMaxZoom = 8.0
        /// The layer's opacity: strong enough for the colors to read on the
        /// dark map.
        static let stormOpacity = 0.75
        private var storms = true, centre: Coordinate?
        private var stormURL: String?
        private var stormsCheckedBucket = -1
        /// While IEM has failed, NWS draws until this bucket, and then IEM is
        /// asked again (6 buckets: 30 minutes).
        private var nwsUntilBucket = -1

        func setWeather(storms: Bool, at centre: Coordinate) {
            self.storms = storms
            self.centre = centre
            applyWeather()
        }

        /// Called on every update; does work only when something is due: a new
        /// five-minute bucket (the mosaic is redrawn that often), or the view
        /// moving into or out of the US.
        private func applyWeather() {
            guard styleLoaded, let style = map?.style else { return }
            guard storms, let c = centre else {
                remove("storms", from: style)
                stormURL = nil
                stormsCheckedBucket = -1
                return
            }
            guard WeatherRadar.covers(lat: c.lat, lon: c.lon) else {
                remove("storms", from: style)
                stormURL = nil
                stormsCheckedBucket = -1
                WeatherRadar.setSource(.outside)
                return
            }
            let bucket = WeatherRadar.bucket()
            if bucket != stormsCheckedBucket {
                stormsCheckedBucket = bucket
                let askIEM = bucket >= nwsUntilBucket
                Task { await refreshStorms(bucket: bucket, near: c, askIEM: askIEM) }
            }
        }

        /// Asks IEM for the tile under the view; if it answers with a picture
        /// the map draws IEM's tiles. If it fails, NWS's draw for the next 30
        /// minutes, and then IEM is asked again. A fresh `t` each five minutes
        /// (one URL for every phone in that bucket) makes MapLibre load the new
        /// picture instead of keeping the tiles it has.
        private func refreshStorms(bucket: Int, near c: Coordinate, askIEM: Bool) async {
            let useIEM = askIEM ? await WeatherRadar.iemAnswers(near: c) : false
            let url = useIEM ? "\(Self.iemTiles)?t=\(bucket)" : "\(Self.nwsTiles)&t=\(bucket)"
            await MainActor.run {
                // A check cut off because the app left the screen (iOS
                // suspends its network) says nothing about IEM: keep what is
                // drawn and ask again on the next update, with no NWS hold.
                if askIEM && !useIEM && UIApplication.shared.applicationState != .active {
                    if self.stormsCheckedBucket == bucket { self.stormsCheckedBucket = -1 }
                    return
                }
                if askIEM && !useIEM {
                    self.nwsUntilBucket = bucket + WeatherRadar.fallbackBuckets
                }
                guard self.storms, self.stormsCheckedBucket == bucket, let style = self.map?.style else { return }
                WeatherRadar.setSource(useIEM ? .iem : .nws)
                guard url != self.stormURL else { return }
                self.stormURL = url
                self.addRaster("storms", url: url, opacity: Self.stormOpacity,
                               maxZoom: useIEM ? Self.iemMaxZoom : Self.nwsMaxZoom, to: style)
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

/// The weather radar's coverage and source (#130). NOAA's NEXRAD covers the
/// US: the lower 48, Alaska, Hawaii, Puerto Rico and Guam. IEM's n0q tiles
/// had echoes in all of them when looked at (2026-12-10; IEM's docs do not
/// promise it), so IEM draws everywhere the radar covers and NWS only while
/// IEM fails. Elsewhere the map has no weather layer, and Settings says why.
enum WeatherRadar {
    /// `nws` keeps the stored value it had when NOAA's WMS was the main source.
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

    /// The five-minute bucket that makes each refresh a fresh URL.
    static func bucket(_ now: Date = Date()) -> Int { Int(now.timeIntervalSince1970) / 300 }

    /// How long NWS draws after IEM fails before IEM is asked again: 30 minutes.
    static let fallbackBuckets = 6

    /// A Web Mercator tile's box in EPSG:3857 metres: minX,minY,maxX,maxY.
    static func bbox3857(z: Int, x: Int, y: Int) -> String {
        let half = 20037508.342789244, size = 2 * half / Double(1 << z)
        let minX = -half + Double(x) * size, maxY = half - Double(y) * size
        return String(format: "%.3f,%.3f,%.3f,%.3f", minX, maxY - size, minX + size, maxY)
    }

    /// Whether IEM gives a picture for the zoom-6 tile under `c`.
    static func iemAnswers(near c: Coordinate) async -> Bool {
        let z = 6, n = Double(1 << z)
        let lat = max(-85.0, min(85.0, c.lat)) * .pi / 180
        let x = Int((c.lon + 180) / 360 * n), y = Int((1 - log(tan(lat) + 1 / cos(lat)) / .pi) / 2 * n)
        let last = (1 << z) - 1
        let tile = MapBackgroundView.Coordinator.iemTiles
            .replacingOccurrences(of: "{z}", with: String(z))
            .replacingOccurrences(of: "{x}", with: String(min(max(x, 0), last)))
            .replacingOccurrences(of: "{y}", with: String(min(max(y, 0), last)))
        guard let url = URL(string: tile + "?t=\(bucket())"),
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
