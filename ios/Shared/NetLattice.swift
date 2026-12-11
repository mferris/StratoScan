import Foundation

/// Distance over the ground, as the relay measures it.
///
/// This file held the relay's fixed lattice of adsb.lol discs, which the app
/// named when it asked for one (#68). Since 2026-12-11 the app asks the relay
/// about an area instead (NetworkFeed, /v1/net/aircraft), and only this is left.
enum NetLattice {
    /// Great-circle distance in nm, as the relay measures it.
    static func nm(_ lat1: Double, _ lon1: Double, _ lat2: Double, _ lon2: Double) -> Double {
        let r = Double.pi / 180, p1 = lat1 * r, p2 = lat2 * r
        let a = pow(sin((p2 - p1) / 2), 2) + cos(p1) * cos(p2) * pow(sin((lon2 - lon1) * r / 2), 2)
        return 3440.065 * 2 * asin(min(1, a.squareRoot()))
    }
}
