import Foundation

/// ADS-B carries no aircraft type/model info directly. tar1090 (already
/// installed alongside readsb on the Pi) ships its own local hex ->
/// [registration, icaoType, flags, typeLong] database, split into a prefix
/// trie of small same-origin JSON files. We read that same data directly
/// (not tar1090's code — its own license is unclear ["Other"/NOASSERTION on
/// GitHub] — this is a fresh implementation reading the same public data
/// files, mirroring the web version's lookupType()).
actor AircraftTypeClient {
    private var databaseFolder: String?
    /// What the radar's types table says of each type code: its name, its
    /// ICAO Doc 8643 description (L2J) and its wake class (L, M, H, J).
    private struct TypeRow { let label: String?; let desc: String?; let wtc: String? }
    private var typeCodeTable: [String: TypeRow] = [:]
    private var shardCache: [String: Task<[String: JSONValue]?, Never>] = [:]
    private var hexTypeCache: [String: TypeInfo?] = [:]

    /// One aircraft's type: the label shown, and what its picture is chosen
    /// by when there is no photo of it (#216). Any of them may be missing.
    struct TypeInfo: Equatable { let label: String?; let code: String?; let desc: String?; let wtc: String? }
    private var warmedAt = Date.distantPast

    func warmUp() async {
        warmedAt = Date()
        await discoverDatabaseFolder()
        await loadTypeCodeTable()
    }

    /// Each of the radar's files with a time limit of its own (#86,
    /// 2026-10-26): they were asked with iOS's 60 s default and no limit in
    /// all, and every untyped aircraft's look-up waited on the same shard.
    private static func get(_ path: String) async throws -> Data {
        let (data, resp) = try await URLSession.bounded.data(for: URLRequest(url: APIConfig.url(path), timeoutInterval: 8))
        guard (resp as? HTTPURLResponse)?.statusCode == 200 else { throw URLError(.badServerResponse) }
        return data
    }

    private func discoverDatabaseFolder() async {
        // on the address the radar answers at, not whatever was last chosen
        await Endpoint.shared.resolve()
        do {
            let data = try await Self.get("/tar1090/index.html")
            guard let html = String(data: data, encoding: .utf8) else { return }
            if let range = html.range(of: #"databaseFolder\s*=\s*"([^"]+)""#, options: .regularExpression) {
                let match = String(html[range])
                if let quoteRange = match.range(of: #""[^"]+""#, options: .regularExpression) {
                    databaseFolder = String(match[quoteRange]).replacingOccurrences(of: "\"", with: "")
                }
            }
        } catch {
            // type lookups just stay disabled; everything else still works
        }
    }

    private func loadTypeCodeTable() async {
        guard let databaseFolder else { return }
        do {
            let data = try await Self.get("/tar1090/\(databaseFolder)/icao_aircraft_types2.js")
            guard let dict = try JSONSerialization.jsonObject(with: data) as? [String: [Any]] else { return }
            for (code, entry) in dict {
                let typeLong = entry.first as? String
                let desc = entry.count > 1 ? (entry[1] as? String).flatMap { $0.count == 3 ? $0 : nil } : nil
                let wtc = entry.count > 2 ? (entry[2] as? String).flatMap { $0.isEmpty ? nil : $0 } : nil
                if typeLong != nil || desc != nil {
                    typeCodeTable[code.uppercased()] = TypeRow(label: typeLong.map(Self.humanize), desc: desc, wtc: wtc)
                }
            }
        } catch {
            // fine — per-hex typeLong (below) still covers most aircraft on its own
        }
    }

    /// "CIRRUS SR-22" -> "Cirrus SR-22": only re-cases words that are ALL
    /// CAPS (manufacturer names), leaving model numbers like "SR-22" as-is.
    private static func humanize(_ s: String) -> String {
        s.split(separator: " ").map { word -> String in
            let w = String(word)
            guard w.uppercased() == w, w.rangeOfCharacter(from: .letters) != nil else { return w }
            return w.prefix(1) + w.dropFirst().lowercased()
        }.joined(separator: " ")
    }

    private func fetchShard(_ bkey: String) async -> [String: JSONValue]? {
        if let task = shardCache[bkey] { return await task.value }
        guard let databaseFolder else { return nil }
        let task = Task<[String: JSONValue]?, Never> {
            do {
                let data = try await Self.get("/tar1090/\(databaseFolder)/\(bkey).js")
                return try JSONDecoder().decode([String: JSONValue].self, from: data)
            } catch {
                return nil
            }
        }
        shardCache[bkey] = task
        let shard = await task.value
        if shard == nil { shardCache[bkey] = nil }      // asked again for the next aircraft
        return shard
    }

    /// Walks the same prefix-trie structure tar1090 stores its hex database
    /// in: each shard either has the remaining hex suffix as a direct key,
    /// or a "children" list naming deeper shards to descend into.
    func lookupType(hex: String) async -> String? { await lookupTypeInfo(hex: hex)?.label }

    func lookupTypeInfo(hex: String) async -> TypeInfo? {
        if let cached = hexTypeCache[hex] { return cached }
        // Not found at launch (the radar out of reach then): looked for again
        // a minute later, not left off for the rest of the session.
        if databaseFolder == nil, Date().timeIntervalSince(warmedAt) > 60 { await warmUp() }
        guard databaseFolder != nil else { return nil }

        let icao = hex.uppercased()
        var level = 1
        var entry: JSONValue?

        while level <= icao.count {
            let bkey = String(icao.prefix(level))
            guard let data = await fetchShard(bkey) else { break }
            let dkey = String(icao.dropFirst(level))
            if let found = data[dkey] {
                entry = found
                break
            }
            if case .array(let children)? = data["children"],
               let nextChar = dkey.first,
               children.contains(.string(bkey + String(nextChar))) {
                level += 1
                continue
            }
            break
        }

        // [registration, type code, flags, long name]: a row cut short after
        // the code still gives the code.
        var info: TypeInfo?
        if case .array(let arr)? = entry, arr.count >= 2 {
            // The flags, one digit each: the third is PIA, the fourth LADD. For
            // a radar whose own list hasn't said.
            if arr.count >= 3, case .string(let f) = arr[2] {
                let bits = Array(f)
                let at = { (i: Int) in bits.count > i && bits[i] == "1" }
                _ = PublicBuild.leavesOut(hex, dbFlags: (at(2) ? 4 : 0) | (at(3) ? 8 : 0))
            }
            var code: String?
            if case .string(let c) = arr[1] { code = AircraftArt.typeCode(c) }
            let row = code.flatMap { typeCodeTable[$0] }
            var label = row?.label
            if arr.count >= 4, case .string(let typeLong) = arr[3], !typeLong.isEmpty { label = Self.humanize(typeLong) }
            if label != nil || code != nil {
                info = TypeInfo(label: label, code: code, desc: row?.desc, wtc: row?.wtc)
            }
        }

        hexTypeCache[hex] = info
        return info
    }
}

/// Minimal untyped JSON value — the hex-db shard entries are heterogeneous
/// arrays ([String, String, String, String] with possible nulls), and
/// "children" is an array of strings alongside them in the same object.
enum JSONValue: Decodable, Equatable {
    case string(String)
    case array([JSONValue])
    case null

    init(from decoder: Decoder) throws {
        let c = try decoder.singleValueContainer()
        if let s = try? c.decode(String.self) { self = .string(s); return }
        if let a = try? c.decode([JSONValue].self) { self = .array(a); return }
        self = .null
    }
}
