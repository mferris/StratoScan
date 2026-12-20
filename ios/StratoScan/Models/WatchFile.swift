import Foundation

/// The watches as they are kept on the phone: one file,
/// Application Support/Watches/watches.json, in the app's own container
/// (not the app group, so no extension reads it) and in a directory left out
/// of backups (#153). `{"v":1,"watches":[...]}`, keys sorted.
///
/// A file that cannot be understood is moved aside, never written over;
/// nothing from AeroDataBox is kept in a file set aside (it is taken out, or
/// the file is deleted when it cannot be). A file from a newer build (`v`
/// above this one's) is left exactly as it is: this build does not open it.
struct WatchFile {
    static let version = 1
    static let name = "watches.json"
    static let corruptName = "watches.corrupt.json"

    let directory: URL
    var url: URL { directory.appendingPathComponent(Self.name) }

    init(directory: URL) { self.directory = directory }

    /// Application Support/Watches in the app's own container.
    static func defaultDirectory() -> URL {
        let base = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask).first
            ?? FileManager.default.temporaryDirectory
        return base.appendingPathComponent("Watches", isDirectory: true)
    }

    struct Loaded: Equatable {
        var watches: [Watch] = []
        /// The list must not be saved: the file is a newer build's, or it
        /// could not be read just now (before the first unlock) or moved
        /// aside.
        var readOnly = false
        /// Worth reading again later: the file was there and could not be
        /// opened.
        var retry = false
        /// The file made no sense and is now watches.corrupt.json.
        var movedAside = false
    }

    enum SaveError: Error, Equatable { case newerFile, unreadable }

    private struct Stored: Codable { var v: Int; var watches: [Watch] }
    private struct Header: Decodable { var v: Int }
    private enum Existing { case none, unreadable, corrupt, newer, good([Watch]) }

    /// What is on the phone. A missing file is an empty list.
    func load() -> Loaded {
        keepOutOfBackups()
        defer { scrubSetAside() }
        switch existing() {
        case .none:
            return Loaded()
        case .unreadable:
            return Loaded(readOnly: true, retry: true)
        case .newer:
            return Loaded(readOnly: true)
        case .corrupt:
            return moveAside() ? Loaded(movedAside: true) : Loaded(readOnly: true)
        case .good(let watches):
            return Loaded(watches: watches)
        }
    }

    /// One atomic write of the whole list. Refuses to replace a newer
    /// build's file or one that cannot be read; a file that makes no sense
    /// is moved aside first.
    func save(_ watches: [Watch]) throws {
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        keepOutOfBackups()
        switch existing() {
        case .newer: throw SaveError.newerFile
        case .unreadable: throw SaveError.unreadable
        case .corrupt:
            if !moveAside() { throw SaveError.unreadable }
            scrubSetAside()
        case .none, .good: break
        }
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.sortedKeys, .withoutEscapingSlashes]
        let data = try encoder.encode(Stored(v: Self.version, watches: watches))
        // Readable in the background after the first unlock, which the
        // rules that match a watch will need; never before it.
        try data.write(to: url, options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])
        // The atomic write put a new file in place of the old one; a mark
        // on the file itself would be gone, so the mark is on the directory.
        keepOutOfBackups()
    }

    /// Watches, notes and secrets never go into an iCloud or computer
    /// backup. Set on the directory when it is made and looked at again on
    /// every load and save.
    var isExcludedFromBackup: Bool {
        var dir = directory
        dir.removeAllCachedResourceValues()
        return (try? dir.resourceValues(forKeys: [.isExcludedFromBackupKey]))?.isExcludedFromBackup ?? false
    }

    private func keepOutOfBackups() {
        guard FileManager.default.fileExists(atPath: directory.path), !isExcludedFromBackup else { return }
        var dir = directory
        var values = URLResourceValues()
        values.isExcludedFromBackup = true
        try? dir.setResourceValues(values)
    }

    private func existing() -> Existing {
        guard FileManager.default.fileExists(atPath: url.path) else { return .none }
        guard let data = try? Data(contentsOf: url) else { return .unreadable }
        guard let header = try? JSONDecoder().decode(Header.self, from: data), header.v >= 1 else { return .corrupt }
        if header.v > Self.version { return .newer }
        // Read whole, here and before a save: a file with this build's
        // version and anything else inside is not a list to write over.
        guard let stored = try? JSONDecoder().decode(Stored.self, from: data) else { return .corrupt }
        return .good(stored.watches)
    }

    /// Every file set aside, without the keys that hold AeroDataBox's data
    /// (`schedule`, `lookup`): taken out of each watch when the file reads
    /// as JSON, else the file is deleted. Nothing can be told of an
    /// unreadable file's fetch times, so it cannot wait out the six days.
    func scrubSetAside() {
        let fm = FileManager.default
        guard let names = try? fm.contentsOfDirectory(atPath: directory.path) else { return }
        for name in names where name.hasPrefix("watches.corrupt") && name.hasSuffix(".json") {
            let at = directory.appendingPathComponent(name)
            guard let data = try? Data(contentsOf: at) else { continue }
            let text = String(decoding: data, as: UTF8.self)
            guard text.contains("\"schedule\"") || text.contains("\"lookup\"") else { continue }
            if var top = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any],
               var list = top["watches"] as? [Any] {
                list = list.map { item in
                    guard var w = item as? [String: Any] else { return item }
                    w["schedule"] = nil
                    w["lookup"] = nil
                    return w
                }
                top["watches"] = list
                if let clean = try? JSONSerialization.data(withJSONObject: top, options: [.sortedKeys]),
                   !String(decoding: clean, as: UTF8.self).contains("\"schedule\""),
                   (try? clean.write(to: at, options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])) != nil {
                    continue
                }
            }
            try? fm.removeItem(at: at)
        }
    }

    /// The file out of the way under a name of its own. An earlier one set
    /// aside is kept too.
    private func moveAside() -> Bool {
        let fm = FileManager.default
        var to = directory.appendingPathComponent(Self.corruptName)
        var n = 2
        while fm.fileExists(atPath: to.path) {
            guard n <= 20 else { return false }
            to = directory.appendingPathComponent("watches.corrupt.\(n).json")
            n += 1
        }
        return (try? fm.moveItem(at: url, to: to)) != nil
    }
}
