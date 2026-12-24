import Foundation

/// What the person uses StratoScan for (#242): following flights, or
/// spotting aircraft. Kept on this phone only; a radar set up from the phone
/// is told once, with its claim (RadarSetup). The relay never is.
///
/// Nothing said, "aircraft" and an id this build doesn't know all leave the
/// app as it always was. Only "flights" changes anything: what is shown
/// first, never an alert, a consent, a location or a notification setting.
enum Use: String, CaseIterable {
    case flights, aircraft

    static let key = "stratoscan.use"

    /// A stored id, or one a radar offers; nil when it is none of ours.
    static func read(_ id: String?) -> Use? { id.flatMap(Use.init(rawValue:)) }
    /// What this phone has been told, for code with no view of its own.
    static var current: Use? { read(UserDefaults.standard.string(forKey: key)) }

    static let question = "What will you use StratoScan for?"
    static let radarQuestion = "What will you use this radar for?"
    static let settingsTitle = "What you use it for"
    static let settingsFoot = "Sets what opens first."

    var title: String { self == .flights ? "Flight tracking" : "Aircraft spotting" }
    /// Setup's Done screen, once the radar has it.
    var setLine: String { "Set for \(title.lowercased())." }

    /// Whether a new radar's setup asks (#242): only a radar that offers
    /// both, and only when this phone has no answer of its own.
    static func asks(offered: [String]?, mine: Use?) -> Bool {
        guard mine == nil, let offered else { return false }
        return allCases.allSatisfy { offered.contains($0.rawValue) }
    }
    /// What goes with the claim without asking: this phone's answer, to a
    /// radar that takes it.
    static func sent(offered: [String]?, mine: Use?) -> Use? {
        guard let mine, offered?.contains(mine.rawValue) == true else { return nil }
        return mine
    }
}

/// The first launch's welcome (#119): the question first (#242), then the
/// welcome that goes with the answer. A radar paired or set up while it is
/// up ends it, but never the question: that waits for an answer or Skip.
struct Welcome: Equatable {
    enum Page: Equatable {
        case question
        /// As it was before the question: "Aircraft spotting", and Skip.
        case everyone
        case flights
    }
    /// How a radar came to this phone.
    enum Radar: Equatable {
        /// By its pairing code: it was set up already.
        case paired
        /// Set up from this phone, with what was answered there, if asked.
        case setUp(Use?)
    }

    private(set) var page: Page
    /// Paired while the question was up: its answer ends the welcome.
    private(set) var paired = false
    /// The words about location, before iOS asks, are on every page but the
    /// question.
    var explained: Bool { page != .question }

    /// Answered already, and the app was closed before the welcome's end:
    /// not asked twice.
    init(use: Use? = nil) { page = use.map(Self.page(for:)) ?? .question }

    private static func page(for use: Use) -> Page { use == .flights ? .flights : .everyone }

    /// An answer, or nil for Skip. True when the welcome is over.
    mutating func answer(_ use: Use?) -> Bool {
        if paired { return true }
        page = use.map(Self.page(for:)) ?? .everyone
        return false
    }

    /// A radar has come. True when the welcome is over.
    mutating func came(_ radar: Radar) -> Bool {
        if case .setUp = radar { return true }
        guard page == .question else { return true }
        paired = true
        return false
    }
}

/// What must all be so for the app to open on "My flights and aircraft"
/// instead of the map (#242), as it stands a moment after a launch. The
/// flights themselves are WatchRules.opensList.
struct ListOpening: Equatable {
    var use: Use?
    /// A follow was taken up again: the map opens on it.
    var following = false
    var welcome = false
    var demo = false
    var wall = false
    /// An alert was tapped.
    var tapped = false
    /// A pairing or setup link, or a word about one, is waiting.
    var link = false
    var setup = false
    /// Any other screen is up.
    var sheet = false
    /// An aircraft is selected.
    var selected = false
    /// Launched by iOS, with nobody looking.
    var background = false

    var allowed: Bool {
        use == .flights && !(following || welcome || demo || wall || tapped || link || setup || sheet || selected || background)
    }
}
