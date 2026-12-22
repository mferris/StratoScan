import ActivityKit
import Foundation

/// A Live Activity for an aircraft about to pass over (roadmap 2.4). Started
/// by the StratoScan relay with a push-to-start push when the radar predicts a
/// close pass, and ended by it after the pass. The field names are the JSON
/// keys the relay sends (relay/src/apns.js approachStart/approachEnd).
struct ApproachAttributes: ActivityAttributes {
    struct ContentState: Codable, Hashable {
        /// When the aircraft is expected overhead (unix seconds).
        var etaUnix: Double
        var passed: Bool
        var altFt: Int?
        var distNm: Double?
        var dir: String?
        /// Direction of travel (roadmap 3.4): track in degrees, and the compass
        /// points it's coming from and heading to. Absent from older alerts.
        var trk: Int?
        var from: String?
        var to: String?

        var eta: Date { Date(timeIntervalSince1970: etaUnix) }
    }

    var unit: String
    var hex: String
    var callsign: String
    var type: String
    var reason: String
    /// Whose position it's approaching: "radar", or "you" -- this phone's own
    /// location (roadmap 2.7). Absent from older alerts: the radar.
    var about: String? = nil
    /// Where it's going ("Miami → Newark") and who flies it (#225). iPhone
    /// shows no alert text for a Live Activity push, so the card carries
    /// them. Absent from older alerts; empty when the radar doesn't know.
    var route: String? = nil
    var `operator`: String? = nil
}
