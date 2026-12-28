import SwiftUI

/// About & credits: required attributions and licenses for what the app
/// uses (see THIRD_PARTY_NOTICES.md in the repository).
struct CreditsView: View {
    private var version: String {
        let v = Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "?"
        let b = Bundle.main.object(forInfoDictionaryKey: "CFBundleVersion") as? String ?? "?"
        return "\(v) (\(b))"
    }

    /// The public network's credit, as its service last gave it.
    private let network = NetworkCredit.current

    var body: some View {
        List {
            Section {
                Text("StratoScan shows the aircraft your StratoScan radar hears and the network's aircraft around you, and sends you your radar's alerts.")
                LabeledContent("Version", value: version)
                Link("Privacy policy", destination: Self.privacyURL)
                Link("Source code (MIT license)", destination: URL(string: "https://github.com/mferris/StratoScan")!)
            } footer: {
                Text("StratoScan™ and the StratoScan logo are trademarks of Michael Ferris. © 2026 Michael Ferris.")
            }

            Section("Map") {
                credit("Map data © OpenStreetMap contributors",
                       "Available under the Open Database License.", "https://www.openstreetmap.org/copyright")
                credit("Map style and tiles: OpenFreeMap © OpenMapTiles",
                       nil, "https://openfreemap.org/")
                credit("Airports: OurAirports",
                       "The list \u{201C}Go to a place\u{201D} searches, on this phone. Public domain.", "https://ourairports.com/data/")
                credit("Runways: OpenStreetMap data via the Overpass API",
                       "© OpenStreetMap contributors, ODbL.", "https://overpass-api.de/")
                credit("Weather radar: NOAA National Weather Service",
                       "Quality-controlled NEXRAD radar, rain and snow only, in the US. Public domain.",
                       "https://www.weather.gov/")
                credit("Weather radar while NOAA is down: Iowa Environmental Mesonet",
                       "Iowa State University (NWS NEXRAD). Public domain.",
                       "https://mesonet.agron.iastate.edu/")
            }

            Section("Aircraft") {
                credit("Photos from planespotters.net",
                       "Each photo is credited to its photographer where it is shown.", "https://www.planespotters.net/")
                // When planespotters has no photo of the aircraft: a picture of
                // its type, each under its own free licence (#216).
                credit("Type photos from Wikimedia Commons",
                       "Pictures of the type, not of the aircraft itself, each under its own licence; each is credited where it is shown.",
                       "https://commons.wikimedia.org/")
                credit("Route data: Virtual Radar Server standing data (CC0), contributed by VRS users",
                       nil, "https://github.com/vradarserver/standing-data")
                credit("Flight times and schedules: AeroDataBox",
                       "Informational only. Not for navigation or safety.", "https://aerodatabox.com")
                credit("Turbulence ahead: NOAA Aviation Weather Center",
                       "Forecasts, warnings and pilots' reports, matched to your flight on this phone. Not for flying. Public domain.",
                       "https://aviationweather.gov/")
                credit("Aircraft types and registrations: Mictronics aircraft database via tar1090-db (ODC-By 1.0), read from your radar",
                       nil, "https://github.com/wiedehopf/tar1090-db")
                credit("Privacy flags (FAA LADD and PIA): ADS-B Exchange, via tar1090-db",
                       PublicBuild.isOn ? "No licence stated. An aircraft known to be flagged this way is not shown."
                           : "No licence stated. When your radar knows an aircraft is flagged this way, it is not alerted on, followed or watched.",
                       "https://github.com/wiedehopf/tar1090-db")
                credit("Aircraft your radar didn't hear, and around you: \(network.name)",
                       network.credit + ". Cut to the area shown.", network.url)
                credit("The \(network.license) license", nil, network.licenseURL)
                #if !PUBLIC_BUILD        // which names no owner (#125)
                credit("Registered owners of private aircraft from adsbdb",
                       nil, "https://www.adsbdb.com/")
                #endif
            }

            Section {
                Link("Notices of the libraries inside it", destination: Self.mapLibreNoticesURL)
                Text(Self.mapLibreLicence)
                    .font(.system(.caption2, design: .monospaced))
                    .textSelection(.enabled)
            } header: {
                Text("MapLibre Native")
            }
        }
        .navigationTitle("About & credits")
    }

    static let privacyURL = URL(string: "https://github.com/mferris/StratoScan/blob/main/docs/privacy.md")!
    /// MapLibre Native's own list of what is built into it, for the version
    /// in project.yml (its iOS package carries only the licence below).
    static let mapLibreNoticesURL = URL(string: "https://github.com/maplibre/maplibre-native/blob/ios-v6.28.0/LICENSES.core.md")!

    private func credit(_ title: String, _ detail: String?, _ url: String) -> some View {
        Link(destination: URL(string: url)!) {
            VStack(alignment: .leading, spacing: 2) {
                Text(title).foregroundColor(.primary)
                if let detail { Text(detail).font(.caption).foregroundColor(.secondary) }
            }
        }
    }

    // Verbatim from MapLibre Native's LICENSE.md (BSD 2-Clause), which
    // requires this notice in a binary distribution's materials.
    static let mapLibreLicence = """
    BSD 2-Clause License

    Copyright (c) 2021 MapLibre contributors

    Copyright (c) 2018-2021 MapTiler.com

    Copyright (c) 2014-2020 Mapbox

    Redistribution and use in source and binary forms, with or without \
    modification, are permitted provided that the following conditions are met:

    * Redistributions of source code must retain the above copyright notice, \
    this list of conditions and the following disclaimer.
    * Redistributions in binary form must reproduce the above copyright notice, \
    this list of conditions and the following disclaimer in the documentation \
    and/or other materials provided with the distribution.

    THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS" \
    AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE \
    IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE \
    ARE DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT OWNER OR CONTRIBUTORS BE \
    LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR \
    CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF \
    SUBSTITUTE GOODS OR SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS \
    INTERRUPTION) HOWEVER CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN \
    CONTRACT, STRICT LIABILITY, OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE) \
    ARISING IN ANY WAY OUT OF THE USE OF THIS SOFTWARE, EVEN IF ADVISED OF THE \
    POSSIBILITY OF SUCH DAMAGE.
    """
}
