import ActivityKit
import Foundation

/// The Live Activity for one flight in the list (#172). Started by the person
/// on the flight's page, and kept by the app alone: nothing of it is sent
/// anywhere, and no push updates it. With the app closed the countdown runs
/// on from the last estimate, and the card says when that was.
struct WatchedFlightAttributes: ActivityAttributes {
    /// All of it can change: a flight can be edited, or its route found late.
    struct ContentState: Codable, Hashable {
        enum Phase: String, Codable {
            case flying, approach, lost
            /// On the ground, but not where it was going (or that is not known).
            case ground
            case landed, ended
        }

        var phase: Phase
        var name: String
        /// Airport codes, when known and they fit where the aircraft is.
        var origin: String?
        var destination: String?
        /// When it should land and when it left, worked out (unix seconds).
        /// The landing time stays when it has passed: then it is due.
        var etaUnix: Double?
        var startUnix: Double?
        /// Worked out, not heard: where it is, or that it landed.
        var estimated: Bool
        /// When it was last heard, or for a landing, when that was.
        var atUnix: Double
        /// When the app last wrote the card.
        var saidUnix: Double

        var eta: Date? { etaUnix.map { Date(timeIntervalSince1970: $0) } }
        var start: Date? { startUnix.map { Date(timeIntervalSince1970: $0) } }
        var at: Date { Date(timeIntervalSince1970: atUnix) }

        var route: String {
            switch (origin, destination) {
            case let (o?, d?): return "\(o) → \(d)"
            case let (nil, d?): return "to \(d)"
            case let (o?, nil): return "from \(o)"
            default: return ""
            }
        }
    }

    /// The watch's id.
    var watch: String
}
