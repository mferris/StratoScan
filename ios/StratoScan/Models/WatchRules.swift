import Foundation

/// The rules a watch lives by that need no network and no clock of their
/// own: what may be watched, and when a watch ends (#152, #153). Written
/// down in docs/watch-rules.md and pinned by tests/fixtures/watch-rules.json,
/// which the radar's own engine will be held to as well. `now` is always
/// passed in.
enum WatchRules {
    /// The aircraft database's flags that hide an aircraft: a privacy
    /// address (PIA, 4) or the FAA's limited-data list (LADD, 8). The same
    /// number as the shared table's `hiddenMask`.
    static let hiddenMask = 12
    /// A flight that landed, or that the airline says arrived, is kept an
    /// hour.
    static let flightLandedKeepS = 3_600
    /// A flight the airline cancelled is kept a day from when it was to leave.
    static let flightCancelledKeepS = 86_400
    /// A flight that was matched and never seen to land: two days from when
    /// it was last seen.
    static let flightLostKeepS = 172_800
    /// A flight never matched: its date, the two days after, and half a day
    /// because the date has no time zone.
    static let flightUnmatchedKeepS = 302_400
    static let secretBytes = 32

    // ---- hidden ---------------------------------------------------------------

    /// A hidden aircraft is still drawn and counted, and is never given a
    /// notable reason, alerted on, watched or followed. No flags at all (a
    /// radar older than the flags) hides nothing.
    static func isHidden(dbFlags: Int?) -> Bool {
        ((dbFlags ?? 0) & hiddenMask) != 0
    }

    // ---- what may be watched --------------------------------------------------

    enum Refusal: String, Equatable {
        case hidden
        case privateCategory = "private_category"
        case unknownGroup = "unknown_group"
    }

    /// Why this target may not be watched, or nil when it may. `aircraft` is
    /// the aircraft the watch is about, when one is known. The first that
    /// applies: hidden, a private category, a group the table does not have.
    ///
    /// A government aircraft watched by tail is not refused: its group is
    /// off until the owner turns it on, and naming one airframe is the
    /// owner's own choice. Nor is an ungrouped or unheard-of category.
    static func refusal(target: Watch.Target, dbFlags: Int?, rarePrivate: Bool?, category: String?,
                        groups: NotableGroups) -> Refusal? {
        if isHidden(dbFlags: dbFlags) { return .hidden }
        // The list is asked as well as the radar: an older radar sends no
        // mark, and where the two disagree the list wins.
        if rarePrivate == true || groups.isPrivate(category: category) { return .privateCategory }
        if target.kind == .group, groups.group(target.group) == nil { return .unknownGroup }
        return nil
    }

    static func refusal(target: Watch.Target, aircraft: RawAircraft?, groups: NotableGroups) -> Refusal? {
        refusal(target: target, dbFlags: aircraft?.dbFlags, rarePrivate: aircraft?.rare?.isPrivate,
                category: aircraft?.notable?.category, groups: groups)
    }

    // ---- a new watch ----------------------------------------------------------

    /// Shown on the radar by default only for a flight the owner is on or
    /// is meeting.
    static func defaultShowOnRadar(target: Watch.Target, role: Watch.Role?) -> Bool {
        target.kind == .flight && (role == .onIt || role == .meeting)
    }

    /// What a new watch asks to be told, until the person says otherwise
    /// (#166): someone on the flight wants only the landing; someone meeting
    /// or following it wants the take-off, the approach and the landing. An
    /// aircraft, a type and a group: when one is near.
    static func defaultMoments(target: Watch.Target, role: Watch.Role?) -> [Watch.Moment] {
        guard target.kind == .flight else { return [.near] }
        return role == .onIt ? [.landed] : [.tookOff, .approach, .landed]
    }

    /// A watch as it is kept: moments in order with no repeats, a role only
    /// on a flight, and a group never drawn on the radar.
    static func normalized(_ watch: Watch) -> Watch {
        var w = watch
        let wanted = Set(w.moments)
        w.moments = Watch.Moment.allCases.filter { wanted.contains($0) }
        if w.target.kind != .flight { w.role = nil }
        if w.target.kind == .group { w.showOnRadar = false }
        return w
    }

    /// A new watch, or nil when no secret could be made. `secret` makes the
    /// random bytes (the app passes the system's generator), so that this
    /// file needs nothing but Foundation.
    static func make(target: Watch.Target, role: Watch.Role? = nil, place: Watch.Place,
                     moments: [Watch.Moment], showOnRadar: Bool? = nil, note: String? = nil,
                     now: Int, id: UUID = UUID(), secret: (Int) -> Data?) -> Watch? {
        guard let bytes = secret(secretBytes), bytes.count == secretBytes else { return nil }
        return normalized(Watch(id: id, created: now, target: target, role: role, place: place,
                                moments: moments,
                                showOnRadar: showOnRadar ?? defaultShowOnRadar(target: target, role: role),
                                secret: bytes, note: note, matched: nil))
    }

    // ---- when a watch ends ----------------------------------------------------

    /// When a flight watch ends; nil for an aircraft, a type or a group,
    /// which never end on their own.
    static func expiresAt(_ watch: Watch) -> Int? {
        guard watch.target.kind == .flight else { return nil }
        if let landed = watch.matched?.landedAt { return landed + flightLandedKeepS }
        // Cancelled by the airline: a day after it was to leave.
        if watch.schedule?.status == "cancelled", let sched = watch.schedule?.from.sched {
            return sched + flightCancelledKeepS
        }
        // Arrived, by the airline's word: an hour after its arrival. This
        // ends the flights the radar and the network never heard.
        if watch.schedule?.status == "arrived", let to = watch.schedule?.to, let arr = to.revised ?? to.sched {
            return arr + flightLandedKeepS
        }
        if let seen = watch.matched?.lastSeenAt ?? watch.matched?.firstMatchedAt { return seen + flightLostKeepS }
        // Never matched. A date that is missing or is not a day in the
        // calendar gives way to the day the watch was made.
        let day = watch.target.date.flatMap(dayStart) ?? floorDay(watch.created)
        return day + flightUnmatchedKeepS
    }

    static func isExpired(_ watch: Watch, now: Int) -> Bool {
        guard let at = expiresAt(watch) else { return false }
        return now >= at
    }

    /// 00:00 UTC of a "YYYY-MM-DD" date in Unix seconds; nil unless it is
    /// exactly that form and a real day (2026-13-45 and 2026-02-30 are not:
    /// they are never rolled over into another month).
    static func dayStart(_ date: String) -> Int? {
        let parts = date.split(separator: "-", omittingEmptySubsequences: false)
        guard parts.count == 3, parts[0].count == 4, parts[1].count == 2, parts[2].count == 2,
              date.utf8.allSatisfy({ $0 == 45 || (48...57).contains($0) }),
              let y = Int(parts[0]), let m = Int(parts[1]), let d = Int(parts[2]),
              y >= 1970, (1...12).contains(m) else { return nil }
        let leap = (y % 4 == 0 && y % 100 != 0) || y % 400 == 0
        let lengths = [31, leap ? 29 : 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
        guard (1...lengths[m - 1]).contains(d) else { return nil }
        // days since 1970-01-01 (the civil-calendar count, proleptic Gregorian)
        let yy = m <= 2 ? y - 1 : y
        let era = yy / 400
        let yoe = yy - era * 400
        let doy = (153 * (m + (m > 2 ? -3 : 9)) + 2) / 5 + d - 1
        let doe = yoe * 365 + yoe / 4 - yoe / 100 + doy
        return (era * 146_097 + doe - 719_468) * 86_400
    }

    // ---- what opens first (#242) ------------------------------------------------
    //
    // The phone's own, for someone who uses the app for flights: the radar's
    // copy of these rules has no such thing.

    /// Whether the app opens on the list: a watched flight is in the air, or
    /// leaves within a day and should not be long down. Without the airline's
    /// time, one dated today or tomorrow here, or with no date. `offset` is
    /// this phone's seconds from GMT.
    static func opensList(watches: [Watch], now: Int, offset: Int = TimeZone.current.secondsFromGMT()) -> Bool {
        watches.contains { w in
            guard isAhead(w, now: now) else { return false }
            if isFlying(w) { return true }
            let departs = w.schedule?.departs
            if let end = w.schedule?.arrives.map({ $0 + lateS }) ?? departs.map({ $0 + daySeconds }), now >= end { return false }
            if let departs { return departs <= now + daySeconds }
            guard let day = w.target.date.flatMap(dayStart) else { return true }
            let today = floorDay(now + offset)
            return day == today || day == today + daySeconds
        }
    }

    /// Whether any watched flight is still to come or in the air, as the
    /// list's own sections have it.
    static func hasFlightAhead(watches: [Watch], now: Int) -> Bool {
        watches.contains { isAhead($0, now: now) }
    }

    /// In the air, heard or worked out. Not one that is lost: it has had
    /// time to arrive.
    private static func isFlying(_ w: Watch) -> Bool {
        guard let m = w.matched, m.hex != nil, m.over != true, m.elsewhere != true else { return false }
        return m.state == .airborne || m.state == .estimated || m.state == .approach
    }

    /// A flight that nothing has said is over: neither what was heard nor
    /// the airline. Its times passing say nothing: they were kept when the
    /// app was last open, and the flight may have been delayed since.
    private static func isAhead(_ w: Watch, now: Int) -> Bool {
        guard w.target.kind == .flight, !isExpired(w, now: now) else { return false }
        if isFlying(w) { return true }
        if let m = w.matched, m.over == true || m.elsewhere == true || m.state == .landed || m.state == .probablyLanded {
            return false
        }
        return w.schedule?.status != "cancelled" && w.schedule?.status != "arrived"
    }

    /// How late a flight may be, by the arrival time last kept, and still
    /// open the list.
    static let lateS = 6 * 3_600
    private static let daySeconds = 86_400

    private static func floorDay(_ t: Int) -> Int {
        t - ((t % 86_400) + 86_400) % 86_400
    }
}
