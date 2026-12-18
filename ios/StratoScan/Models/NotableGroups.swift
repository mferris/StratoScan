import Foundation

/// The groups of notable aircraft, their labels, and which upstream
/// categories and types belong to each (#155). One table for the radar, its
/// screen and the app: shared/notable-groups.json, copied here by
/// scripts/notable-groups.py into Assets.xcassets/NotableGroups.dataset.
/// Never edit the copy.
struct NotableGroups: Decodable, Equatable {
    struct Group: Decodable, Equatable, Identifiable {
        let id: String
        let label: String
        /// How far out it is worth telling about, in nautical miles.
        let nm: Double
        /// Told about unless the owner chooses otherwise. Government is off.
        let on: Bool
        let antennaOnly: Bool?
        let silent: Bool?
        let comingUp: Bool?
    }

    let v: Int
    /// The database flags that hide an aircraft (PIA 4, LADD 8).
    let hiddenMask: Int
    let groups: [Group]
    /// plane-alert-db category -> group id.
    let categories: [String: String]
    /// Categories that keep their reason and have no group.
    let ungrouped: [String]
    /// Categories shown in the details only: never a group, never alerted
    /// on, never watched.
    let privateCategories: [String]
    /// ICAO type designator -> group id.
    let types: [String: String]
    /// Types whose group wins over a listing or a military address.
    let typeOverrides: [String: String]
    /// The group of an aircraft in a military address block.
    let military: String
    /// The group of an aircraft never seen by this radar before.
    let first: String

    private enum CodingKeys: String, CodingKey {
        case v, hiddenMask, groups, categories, ungrouped, types, typeOverrides, military, first
        case privateCategories = "private"
    }

    /// With no table (it could not be read) nothing is grouped and nothing
    /// is known to be private; the hidden rule still holds.
    static let empty = NotableGroups(v: 0, hiddenMask: 12, groups: [], categories: [:], ungrouped: [],
                                     privateCategories: [], types: [:], typeOverrides: [:], military: "", first: "")

    /// The table from its JSON; nil when it does not parse.
    static func parse(_ data: Data) -> NotableGroups? {
        try? JSONDecoder().decode(NotableGroups.self, from: data)
    }

    func group(_ id: String?) -> Group? {
        guard let id else { return nil }
        return groups.first { $0.id == id }
    }

    func label(for id: String?) -> String? { group(id)?.label }

    func isPrivate(category: String?) -> Bool {
        guard let category else { return false }
        return privateCategories.contains(category)
    }

    /// The group an aircraft is shown under: the radar's own answer, or,
    /// from a radar older than the groups, its listing's category looked up
    /// here. A private category has none.
    func group(rare: FeedRare?, notable: FeedNotable?) -> Group? {
        if rare?.isPrivate == true || isPrivate(category: notable?.category) { return nil }
        if let g = group(rare?.group) { return g }
        guard rare?.kind == "notable", let category = notable?.category else { return nil }
        return group(categories[category])
    }
}

#if canImport(UIKit)
import UIKit

extension NotableGroups {
    /// The copy built into the app.
    static let shared: NotableGroups = NSDataAsset(name: "NotableGroups").flatMap { parse($0.data) } ?? .empty
}
#endif
