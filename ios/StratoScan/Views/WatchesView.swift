import SwiftUI

// "My flights and aircraft" (#161, #163, #164): the list, a flight's page,
// adding and editing, the pick screen, and the chip and banner on the map.
//
// AeroDataBox's data (a watch's `schedule` and `lookup`, and the tracker's
// `news`) shows only in the list, the search and a flight's page, each with
// its credit: never in the chip or a banner over the map.
//
// Everything here works only while StratoScan is on screen, and says so,
// unless the person has turned on alerts for a closed app (#159).
// Nothing in this file asks the network: it reads the watch list and the
// tracker (WatchTracker), and tells the tracker what the person chose.

// ---- the words ----------------------------------------------------------------

/// What the screens say about a watch. A flight is named as it was typed;
/// times are this phone's and say so once a line, with the time to go
/// first; distances are in nm and come after the time; an estimate is
/// always called one in words.
enum WatchWords {
    static let listTitle = "My flights and aircraft"
    static let sections = ["Upcoming", "In the air", "Landed", "Aircraft"]
    static let empty = "Nothing yet. Add a flight you are taking or meeting. While StratoScan is open on screen it looks for the flight, follows it, and tells you when it takes off, is on approach and lands."
    static let addFlight = "Add a flight"
    static let foot = "For now StratoScan can only tell you while it is open on screen. Keep it open, or open it to check."
    /// For someone looking for turbulence, and its key, with no flight added (#256).
    static let cardOn = "Show on the Lock Screen"
    static let cardOff = "Remove from the Lock Screen"
    static let cardsFull = "The iPhone has no room for another one just now."
    static let cardsOff = "Turn on Live Activities for StratoScan in Settings."
    static let turbulence = "Add a flight to see turbulence ahead of it (US only)."
    static let keptHere = "Kept on this phone only. Not in backups."
    static let onScreenOnly = "For now StratoScan can only tell you while it is open on screen."
    static let newerFile = "These were saved by a newer StratoScan."
    static let notSaved = "Couldn't save. Try again."
    static let cantBeWatched = "This aircraft can't be watched."
    static let removed = "An aircraft was removed from your list because it can no longer be watched."
    static let trailNote = "The trail is only drawn for the time StratoScan was open; gaps are dashed."
    static let looking = "Looking for it. Usually visible from when it taxis, 20 to 40 minutes before it leaves."
    static let noRoute = "Add where it flies from and to, so it can be found"
    static let askPick = "Is this it?"
    static let notFound = "Not found. The airports or date may be wrong, it may fly under another callsign, or its operator may have asked not to be tracked."
    static let networkOff = "The public network is off, so only your radar can find it."
    static let networkOffNoRadar = "The public network is off, so it can't be found. Turn it on in Settings."
    static let notAsking = "It will show here when it is on your map."
    static let allowanceUsed = "The shared network's allowance is used up for now. It will look again later."
    static let unreachable = "Can't reach the network right now"
    static let airlineOnly = "StratoScan only searches for scheduled airline flights. This one will show when it is on your map."
    static let unknownAirline = "We don't know that airline's code yet. Type what air traffic control calls the flight (three letters and the number)."
    static let chooseAirline = "Choose which airline first, under the flight number."
    static let lookingAgain = "Looking again."
    static let lookedLately = "Looked a few minutes ago. It will look again soon."
    static let notANumber = "That doesn't look like a flight number. Type the airline's code and the number, such as XX 123."
    static let notACallsign = "A callsign is three letters and then the number, such as XXX123."
    static let routeNoAnswer = "Can't reach the network right now. Choose the airports, or save and StratoScan will try again."
    static let notIdentified = "For alerts when it's near, your radar must hear it first."
    /// In place of Follow, for an aircraft on the FAA's LADD list or with a
    /// privacy address (#152).
    static let cantBeFollowed = "Can't follow: the owner opted out of tracking."
    static let pickTitle = "Which one is your flight?"

    // ---- the airline's times (docs/flight-lookups.md; the design's 3.9) ----

    static let cancelledByAirline = "Cancelled by the airline"
    static let notInSchedule = "No longer in the airline's schedule. The number may have changed."
    static let notLive = "Times from the schedule. This airport doesn't send live updates."
    static let farAhead = "StratoScan will look up the airline's times when the day is nearer."
    /// The credit for the airline's times (terms 5.4): "from", never "partner"
    /// or "powered by".
    static let credit = "Flight times: AeroDataBox"
    static let creditURL = "https://aerodatabox.com"
    /// Beside the credit wherever the airline's times show.
    static let notForNavigation = "Informational only. Not for navigation or safety."
    static let timesSwitch = "Delays, gate changes and cancellations"

    /// An airport of the airline's schedule, by its city.
    static func city(_ e: Watch.Schedule.End) -> String {
        if let c = e.city, !c.isEmpty { return c }
        return AirportTable.byCode(e.code)?.shortCity ?? e.code
    }

    /// "8:21 am local", and "(2:31 pm your time)" after it when this phone's
    /// zone is another.
    static func local(_ t: Int, _ e: Watch.Schedule.End, phone: TimeZone = .current) -> String {
        let here = FlightSearch.Words.time(t, end: e) + " local"
        guard let yours = FlightSearch.Words.yourTime(t, end: e, phone: phone) else { return here }
        return here + " (" + yours + ")"
    }

    /// A flight's schedule in two lines: "Sat 10 Jan · Leaves Exampleton
    /// 8:21 am local · Delayed 16 min · Gate C19", then "Lands Raleigh 9:31
    /// am local". The day is left out today.
    static func scheduleLines(_ s: Watch.Schedule, now: Int, phone: TimeZone = .current) -> [String] {
        var first: [String] = []
        if let dep = s.departs {
            if let day = FlightSearch.Words.rowDay(dep, end: s.from, now: now) { first.append(day) }
            first.append("Leaves \(city(s.from)) \(local(dep, s.from, phone: phone))")
        }
        let said = FlightSearch.Words.status(s, now: now).words
        if !said.isEmpty && said != "Scheduled" { first.append(said) }
        if let gate = s.from.gate, !gate.isEmpty { first.append("Gate \(gate)") }
        var lines = first.isEmpty ? [] : [first.joined(separator: " · ")]
        if let arr = s.arrives { lines.append("Lands \(city(s.to)) \(local(arr, s.to, phone: phone))") }
        return lines
    }

    /// A cancelled flight that no aircraft is flying: it is over.
    static func cancelled(_ w: Watch) -> Bool {
        guard w.target.kind == .flight, w.schedule?.status == "cancelled" else { return false }
        return w.matched?.hex == nil || w.matched?.state == .waiting
    }

    /// The row of a flight not found yet, with the airline's times.
    private static func scheduled(_ s: Watch.Schedule, status: WatchTracker.Status?, hasRadar: Bool, now: Int,
                                  spoken: Bool) -> String {
        if s.notFoundAt != nil { return notInSchedule }
        var lines = scheduleLines(s, now: now)
        switch status {
        case .networkOff, .notFound, .allowanceUsed, .airlineOnly, .unreachable, .notAsking:
            lines.append(unfound(status, hasRadar: hasRadar))
        default: break
        }
        return lines.joined(separator: spoken ? ". " : "\n")
    }

    /// "Up to date as of 8:02 am. Next check about 8:30 am.", on this
    /// phone's clock.
    static func upToDate(_ fetchedAt: Int, next: Int?, now: Int) -> String {
        let asOf = clock(fetchedAt)
        var text = now - fetchedAt < 60 ? "Checked a moment ago." : "Up to date as of \(asOf)."
        if let next, next > now {
            let then = clock(next)
            text += " Next check about \(then)."
        }
        return text
    }

    /// A time as the airline has it, the scheduled one first when it was
    /// changed; for VoiceOver, "9:31 am, was 9:20 am".
    static func spokenTime(_ e: Watch.Schedule.End) -> String? {
        guard let now = e.revised ?? e.sched else { return nil }
        let shown = FlightSearch.Words.time(now, end: e)
        guard let sched = e.sched, e.revised != nil, e.revised != sched else { return shown }
        return shown + ", was " + FlightSearch.Words.time(sched, end: e)
    }

    // ---- what the airline's times tell (the design's 4.3): in the list and on the page, never over the map ----

    static func changeTitle(_ name: String, _ c: FlightSearch.Change) -> String {
        switch c {
        case .delayed, .landsLate: return "\(name) is delayed"
        case .gateChange: return "\(name) gate change"
        case .cancelled: return "\(name) is cancelled"
        }
    }

    static func changeDetail(_ c: FlightSearch.Change, schedule s: Watch.Schedule?) -> String {
        switch c {
        case .delayed(let min):
            guard let s, let t = s.departs else { return "\(min) min late (airline's time)." }
            return "Now leaves \(FlightSearch.Words.time(t, end: s.from)) \(city(s.from)) time, \(min) min late (airline's time)."
        case .landsLate(let min):
            guard let s, let t = s.arrives else { return "\(min) min late (airline's time)." }
            return "Now lands \(FlightSearch.Words.time(t, end: s.to)) \(city(s.to)) time, \(min) min late (airline's time)."
        case .gateChange(let was, let now):
            return "Now gate \(now) (was \(was))."
        case .cancelled:
            return "The airline lists it as cancelled. Check with the airline."
        }
    }

    static func routeNotFound(_ callsign: String) -> String {
        "We couldn't find a route for \(callsign). The flight may use a different callsign. You can choose the airports, or tap the aircraft on the map and choose 'Track this flight'."
    }

    /// A flight as it was typed, spaced ("XX 123"); an aircraft by its
    /// registration, else its address.
    static func name(_ w: Watch) -> String {
        switch w.target.kind {
        case .flight:
            if let n = w.target.number, !n.isEmpty { return WatchFlightNumber.display(n) }
            return w.target.callsign ?? "Flight"
        case .aircraft: return w.target.reg ?? w.target.callsign ?? (w.target.hex ?? "Aircraft").uppercased()
        case .type: return w.target.typeCode.map { "Every \($0)" } ?? "Type"
        case .group: return w.target.group.map { NotableGroups.shared.label(for: $0) ?? $0 } ?? "Group"
        }
    }

    /// The row's name: the note beside it, when there is one. The note is
    /// never put in a banner.
    static func title(_ w: Watch) -> String {
        guard let note = w.note?.trimmingCharacters(in: .whitespaces), !note.isEmpty else { return name(w) }
        return name(w) + " · " + note
    }

    /// "1 h 20 min"; spoken, "1 hour 20 minutes".
    static func duration(_ seconds: Int, spoken: Bool = false) -> String {
        let minutes = max(1, Int((Double(seconds) / 60).rounded()))
        let h = minutes / 60, m = minutes % 60
        if spoken {
            let hours = h == 1 ? "1 hour" : "\(h) hours"
            let mins = m == 1 ? "1 minute" : "\(m) minutes"
            return h == 0 ? mins : (m == 0 ? hours : hours + " " + mins)
        }
        return h == 0 ? "\(m) min" : (m == 0 ? "\(h) h" : "\(h) h \(m) min")
    }

    /// A time of day on this phone's clock.
    static func clock(_ t: Int) -> String {
        Date(timeIntervalSince1970: TimeInterval(t)).formatted(date: .omitted, time: .shortened)
    }

    /// A day and a time on this phone's clock.
    static func dayAndClock(_ t: Int) -> String {
        Date(timeIntervalSince1970: TimeInterval(t)).formatted(date: .abbreviated, time: .shortened)
    }

    /// Distances are in nm everywhere in the app; VoiceOver says "nautical
    /// miles", never "miles".
    static func miles(_ nm: Double, spoken: Bool = false) -> String {
        let n = Int(nm.rounded())
        return spoken ? (n == 1 ? "1 nautical mile" : "\(n) nautical miles") : "\(n) nm"
    }

    static func ordinal(_ day: Int) -> String {
        let tens = day % 100
        if tens >= 11 && tens <= 13 { return "\(day)th" }
        switch day % 10 {
        case 1: return "\(day)st"
        case 2: return "\(day)nd"
        case 3: return "\(day)rd"
        default: return "\(day)th"
        }
    }

    /// "on the evening of the 9th", on this phone's clock.
    static func dayPart(_ t: Int, calendar: Calendar = .current) -> String {
        let c = calendar.dateComponents([.day, .hour], from: Date(timeIntervalSince1970: TimeInterval(t)))
        let day = ordinal(c.day ?? 1)
        switch c.hour ?? 12 {
        case 0..<5: return "early on the \(day)"
        case 5..<12: return "on the morning of the \(day)"
        case 12..<17: return "on the afternoon of the \(day)"
        case 17..<22: return "on the evening of the \(day)"
        default: return "late on the \(day)"
        }
    }

    /// The airport an aircraft is at: the nearest one, never taken to be
    /// the flight's origin.
    static func airportAt(_ heard: Watch.Heard?) -> String? {
        guard let heard else { return nil }
        return AirportTable.nearest(Coordinate(lat: heard.lat, lon: heard.lon), within: WatchMatch.landedNm)?.code
    }

    /// "Lands in about 1 h 20 min (about 14:32 your time, estimated)."
    static func lands(_ etaS: Int?, now: Int, spoken: Bool) -> String? {
        guard let etaS, etaS > 0 else { return nil }
        return "Lands in about \(duration(etaS, spoken: spoken)) (about \(clock(now + etaS)) your time, estimated)."
    }

    /// Which part of the list a watch is in: an index into `sections`.
    static func section(_ w: Watch) -> Int {
        guard w.target.kind == .flight else { return 3 }
        // cancelled by the airline: over, unless an aircraft is flying it
        if cancelled(w) { return 2 }
        guard let m = w.matched, m.hex != nil, let state = m.state else { return 0 }
        if m.over == true { return 2 }
        switch state {
        case .landed, .probablyLanded: return 2
        case .waiting: return m.elsewhere == true ? 2 : 0
        case .airborne, .estimated, .approach, .lost: return m.elsewhere == true ? 2 : 1
        }
    }

    /// A flight that is over: its page is opened, not the map.
    static func ended(_ w: Watch) -> Bool {
        if cancelled(w) { return true }
        guard let m = w.matched else { return false }
        return m.over == true || m.state == .landed || m.state == .probablyLanded
    }

    /// The row's line under the name. `asked`: the radar is asked to tell of
    /// it (WatchListReporter.asks), which is all there is for a type.
    static func line(_ w: Watch, status: WatchTracker.Status?, mark: WatchMark?, hasRadar: Bool, now: Int,
                     asked: Bool = false, spoken: Bool = false) -> String {
        guard w.target.kind == .flight else { return aircraftLine(w, mark: mark, asked: asked) }
        if case .doubtful = status { return askPick }
        if cancelled(w) { return cancelledByAirline }
        guard let m = w.matched, m.hex != nil else {
            if let s = w.schedule { return scheduled(s, status: status, hasRadar: hasRadar, now: now, spoken: spoken) }
            return unfound(status, hasRadar: hasRadar)
        }
        var text = found(m, mark: mark, now: now, spoken: spoken)
        // In the air: the radar's estimate first, then the airline's time.
        if let s = w.schedule, let arr = s.arrives, m.over != true, m.elsewhere != true,
           [.airborne, .estimated, .approach].contains(m.state ?? .waiting) {
            text = sentence(text) + " Airline's time \(FlightSearch.Words.time(arr, end: s.to)) \(city(s.to)) time."
        }
        // The row keeps its last state and says why it is not newer.
        let stale = m.state == .estimated || m.state == .lost
        switch status {
        case .unreachable: text = sentence(text) + " " + unreachable + "."
        case .allowanceUsed where stale: text = sentence(text) + " " + allowanceUsed
        case .networkOff where stale: text = sentence(text) + " " + (hasRadar ? networkOff : networkOffNoRadar)
        default: break
        }
        return text
    }

    /// A line closed with a full stop, so another can follow it.
    static func sentence(_ text: String) -> String {
        guard let last = text.last, last != ".", last != "?", last != "!" else { return text }
        return text + "."
    }

    private static func unfound(_ status: WatchTracker.Status?, hasRadar: Bool) -> String {
        switch status {
        case .beforeWindow(let t): return "Starts looking \(dayPart(t)), your time."
        case .noRoute: return noRoute
        case .notFound: return notFound
        case .networkOff: return hasRadar ? networkOff : networkOffNoRadar
        case .notAsking: return notAsking
        case .allowanceUsed: return allowanceUsed
        case .airlineOnly: return airlineOnly
        case .unreachable: return looking + " " + unreachable + "."
        default: return looking
        }
    }

    private static func found(_ m: Watch.Matched, mark: WatchMark?, now: Int, spoken: Bool) -> String {
        let landed = m.fired?.last { $0.moment == .landed }
        let at = m.landedAt ?? landed?.at
        if m.over == true {
            return at.map { "Probably landed about \(clock($0)) your time (estimated; StratoScan was not open)." }
                ?? "Probably landed (estimated; StratoScan was not open)."
        }
        let here = airportAt(m.last)
        if m.elsewhere == true, m.state != .landed, m.state != .probablyLanded {
            return here.map { "On the ground at \($0), not its destination." } ?? "On the ground, not at its destination."
        }
        switch m.state ?? .waiting {
        case .landed:
            if landed?.timeEstimated == true {
                let place = m.destination.map { " at \($0)" } ?? ""
                let due = at.map { "; it was due about \(clock($0)) your time (estimated)." } ?? "."
                return "Landed. On the ground\(place) when StratoScan was opened" + due
            }
            return at.map { "Landed \(clock($0)) your time" } ?? "Landed"
        case .probablyLanded:
            return at.map { "Probably landed about \(clock($0)) your time (estimated)" } ?? "Probably landed (estimated)"
        case .waiting:
            guard m.last != nil else { return looking }
            return here.map { "On the ground at \($0)" } ?? "On the ground"
        case .airborne:
            var parts = ["In the air."]
            if let l = lands(mark?.etaS, now: now, spoken: spoken) { parts.append(l) }
            if let left = mark?.leftNm { parts.append("\(miles(left, spoken: spoken)) to go.") }
            if let off = m.fired?.last(where: { $0.moment == .tookOff }), off.timeEstimated == true {
                // the landing time has said "your time" already
                let origin = m.origin ?? "its origin"
                parts.append("Left \(origin) about \(clock(off.at)) (estimated).")
            }
            return parts.joined(separator: " ")
        case .estimated:
            var parts = [(m.lastSeenAt.map { "Out of coverage since \(clock($0))." } ?? "Out of coverage."), "Position estimated."]
            if let l = lands(mark?.etaS, now: now, spoken: spoken) { parts.append(l) }
            return parts.joined(separator: " ")
        case .approach:
            guard let eta = mark?.etaS, eta > 0 else { return "On approach (estimated)" }
            return "On approach, about \(duration(eta, spoken: true)) (estimated)"
        case .lost:
            return "Lost it." + (m.lastSeenAt.map { " Last heard \(clock($0)) your time." } ?? "") + " Still looking."
        }
    }

    private static func aircraftLine(_ w: Watch, mark: WatchMark?, asked: Bool) -> String {
        guard w.target.kind == .aircraft else {
            if let at = w.matched?.nearAt { return "Last near your radar on \(dayAndClock(at)) your time." }
            if w.fromRadar == nil { return "Not looked for yet in this version." }
            if !w.moments.contains(.near) { return "Alerts are off on this phone." }
            return asked ? "Your radar alerts you when one is near." : "No alerts while alerts with the app closed are off."
        }
        if mark?.position != nil { return "On the map now." }
        if let at = w.heardAt, at > (w.matched?.nearAt ?? 0) { return "Last heard by your radar on \(dayAndClock(at)) your time." }
        if let at = w.matched?.nearAt { return "Last near your radar on \(dayAndClock(at)) your time." }
        return "Not seen yet"
    }

    /// The whole row as one sentence, for VoiceOver.
    static func spoken(_ w: Watch, status: WatchTracker.Status?, mark: WatchMark?, hasRadar: Bool, now: Int, asked: Bool = false) -> String {
        title(w) + ", " + line(w, status: status, mark: mark, hasRadar: hasRadar, now: now, asked: asked, spoken: true)
    }

    /// A flight's row over the map, under its name: "Lands in about 1 h 20
    /// min (estimated)".
    /// "In the air" is said only of a flight that is heard: one whose place
    /// is worked out, or that is lost, says so. It is drawn over the map, so
    /// it reads only what the radar heard and what the person chose: never
    /// the airline's times (AeroDataBox).
    static func chip(_ w: Watch, mark: WatchMark?) -> String {
        let state = w.matched?.state
        if state == .lost { return "Lost, still looking" }
        guard let eta = mark?.etaS, eta > 0 else {
            switch state {
            case .estimated: return "Position estimated"
            case .approach: return "On approach"
            default: return "In the air"
            }
        }
        return state == .approach
            ? "On approach, about \(duration(eta)) (estimated)"
            : "Lands in about \(duration(eta)) (estimated)"
    }

    /// The watched flights in the air, by what the radar heard. Never one
    /// picked by the airline's times: nothing from AeroDataBox is drawn over
    /// the map.
    static func flying(_ watches: [Watch]) -> [Watch] {
        watches.filter { $0.target.kind == .flight && section($0) == 1 }
    }
    /// The followed aircraft is one of them, and its row stands in for the
    /// follow chip (#259).
    static func isFollowed(_ w: Watch, _ hex: String?) -> Bool {
        guard let hex, let its = w.matched?.hex else { return false }
        return its.lowercased() == hex.lowercased()
    }
    static func together(_ n: Int, shown: Bool, tooFar: Bool = false) -> String {
        let all = n == 2 ? "both" : "all \(n)"
        if tooFar { return "Too far apart to show \(all)" }
        return shown ? "Showing \(all)" : "Show \(all)"
    }

    // ---- banners (#166): on screen only, the flight as typed, never the note ----

    static func bannerTitle(_ b: WatchTracker.Banner) -> String {
        if let said = b.said { return said }      // the radar's alert, as its notification has it
        if case .onTheMap = b.kind { return "\(b.name) is on the map" }
        if case .added(let radar, let more) = b.kind {
            return b.name + (more > 0 ? " and \(more) more were" : " was") + " added on \(radar ?? "your radar")"
        }
        guard case .moment(let fired) = b.kind else { return b.name }
        switch fired.moment {
        case .tookOff: return fired.timeEstimated == true ? "\(b.name) has taken off" : "\(b.name) took off"
        case .heard: return "\(b.name) is picked up by your radar"
        case .near: return b.place == .me ? "\(b.name) is near you" : "\(b.name) is near your radar"
        case .approach:
            return b.heardNearRadar ? "\(b.name) is on approach, picked up by your radar" : "\(b.name) is on approach"
        case .landed:
            if fired.certain == false { return "\(b.name) probably landed" }
            return fired.timeEstimated == true ? "\(b.name) has landed" : "\(b.name) landed"
        }
    }

    static func bannerDetail(_ b: WatchTracker.Banner, spoken: Bool = false) -> String {
        guard b.said == nil, case .moment(let fired) = b.kind else { return "" }
        let time = clock(fired.at)
        switch fired.moment {
        case .tookOff:
            if fired.timeEstimated == true {
                let origin = b.origin ?? "its origin"
                return "Left \(origin) about \(time) your time (estimated)."
            }
            return [b.origin.map { "From \($0)" }, b.destination.map { "for \($0)" }].compactMap { $0 }
                .joined(separator: ", ").capitalizedFirst.withStop
        case .heard:
            return b.nm.map { "\(miles($0, spoken: spoken)) from your radar." } ?? ""
        case .near:
            return b.nm.map { "\(miles($0, spoken: spoken)) away." } ?? ""
        case .approach:
            return fired.etaS.map { "About \(duration($0, spoken: true)) out (estimated)." } ?? ""
        case .landed:
            let at = b.destination.map { " at \($0)" } ?? ""
            let near = b.destination.map { "Near \($0), about" } ?? "About"
            if fired.certain == false {
                return b.over ? "About \(time) your time (estimated). StratoScan was not open."
                              : "\(near) \(time) your time (estimated)."
            }
            if fired.timeEstimated == true {
                return "On the ground\(at). It was due about \(time) your time (estimated)."
            }
            return b.destination.map { "At \($0), \(time) your time." } ?? "\(time) your time."
        }
    }

    // ---- the pick screen (#164) ----

    /// Where a candidate is: "near A", or "312 nm from B".
    static func whereIs(_ a: WatchAircraft, watch: Watch) -> String {
        guard let lat = a.lat, let lon = a.lon else { return "position unknown" }
        let m = watch.matched
        if let o = m?.originPos, o.count == 2, let code = m?.origin,
           WatchMatch.distanceNm([lat, lon], o) <= WatchMatch.matchOriginNm { return "near \(code)" }
        if let d = m?.destinationPos, d.count == 2, let code = m?.destination {
            return "\(miles(WatchMatch.distanceNm([lat, lon], d))) from \(code)"
        }
        if let near = AirportTable.nearest(Coordinate(lat: lat, lon: lon), within: WatchMatch.matchOriginNm) {
            return "near \(near.code)"
        }
        return "away from any airport"
    }

    static func altitude(_ a: WatchAircraft) -> String {
        if a.ground { return "on the ground" }
        guard let ft = a.altFt else { return "altitude unknown" }
        return "\(Int((ft / 100).rounded()) * 100) ft"
    }

    /// Why the person is asked. `several` and `no_origin` have no extra line.
    static func reason(_ doubt: WatchMatch.Doubt, _ a: WatchAircraft, watch: Watch, now: Int) -> String? {
        let m = watch.matched
        let origin = m?.origin ?? "its origin"
        switch doubt {
        case .several, .noOrigin: return nil
        case .unclear: return "This one is flying level near \(origin). It may be arriving there, not leaving."
        case .edge:
            let arriving = watch.target.dateIs == .arrival
            let there = arriving ? m?.destinationPos : m?.originPos
            var t = now
            if arriving, let d = m?.destinationPos, d.count == 2, let lat = a.lat, let lon = a.lon {
                t += Int(WatchMatch.distanceNm([lat, lon], d) / WatchMatch.matchCruiseKt * 3600)
            }
            let days = there.flatMap { $0.count == 2 ? daysEitherSide(of: t, lon: $0[1]) : nil }
            let which = days.map { "the flight for the \(ordinal($0.0)) or the \(ordinal($0.1))" }
                ?? "the flight for the day before or the day after"
            if arriving {
                let destination = m?.destination ?? "its destination"
                return "This one should reach \(destination) close to midnight there, so it could be \(which). Is it yours?"
            }
            let verb = a.ground ? "is at" : "left"
            return "This one \(verb) \(origin) close to midnight there, so it could be \(which). Is it yours?"
        }
    }

    /// The days of the month on either side of the midnight nearest `t` at
    /// a longitude. Longitude stands in for the time zone, as in the rules.
    static func daysEitherSide(of t: Int, lon: Double) -> (Int, Int) {
        let local = t + Int((lon * 240).rounded())
        let midnight = Int((Double(local) / 86_400).rounded()) * 86_400
        var utc = Calendar(identifier: .gregorian)
        utc.timeZone = TimeZone(identifier: "UTC") ?? .current
        func day(_ s: Int) -> Int { utc.component(.day, from: Date(timeIntervalSince1970: TimeInterval(s))) }
        return (day(midnight - 43_200), day(midnight + 43_200))
    }

    // ---- adding (#163) ----

    static func role(_ r: Watch.Role) -> String {
        switch r {
        case .onIt: return "I'm on it"
        case .meeting: return "I'm meeting it"
        case .following: return "Just following"
        }
    }

    static func dateIs(_ d: Watch.DateIs) -> String { d == .arrival ? "the day it arrives" : "the day it leaves" }
    static func dateIsNote(_ d: Watch.DateIs) -> String {
        d == .arrival ? "The day at the arrival airport" : "The day at the departure airport"
    }

    /// "Tell me when it ...".
    static func moment(_ m: Watch.Moment) -> String {
        switch m {
        case .tookOff: return "takes off"
        case .heard: return "is picked up by my radar"
        case .near: return "is near"
        case .approach: return "is on approach"
        case .landed: return "lands"
        }
    }

    static func airport(_ a: Airport) -> String { "\(a.shortCity) (\(a.code))" }
    static func airport(code: String?) -> String {
        guard let code, !code.isEmpty else { return "Not chosen" }
        return AirportTable.byCode(code).map(airport) ?? code
    }

    /// "YYYY-MM-DD" of a day picked on this phone's calendar, and back.
    static func dayString(_ date: Date, calendar: Calendar = .current) -> String {
        let c = calendar.dateComponents([.year, .month, .day], from: date)
        return String(format: "%04d-%02d-%02d", c.year ?? 0, c.month ?? 0, c.day ?? 0)
    }
    static func day(_ text: String?, calendar: Calendar = .current) -> Date? {
        guard let parts = text?.split(separator: "-").map({ Int($0) }), parts.count == 3,
              let y = parts[0], let m = parts[1], let d = parts[2] else { return nil }
        return calendar.date(from: DateComponents(year: y, month: m, day: d, hour: 12))
    }
    static func dayShown(_ text: String?) -> String {
        day(text).map { $0.formatted(date: .abbreviated, time: .omitted) } ?? (text ?? "No date")
    }

    /// "Sat 10 Jan", from "YYYY-MM-DD", as the airline's times write a day.
    static func shortDay(_ text: String?) -> String? {
        var utc = Calendar(identifier: .gregorian)
        utc.timeZone = TimeZone(identifier: "UTC") ?? .current
        guard let d = day(text, calendar: utc) else { return nil }
        let c = utc.dateComponents([.weekday, .day, .month], from: d)
        let weekdays = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"]
        let months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
        guard let wd = c.weekday, let dd = c.day, let mm = c.month, (1...7).contains(wd), (1...12).contains(mm) else { return nil }
        return "\(weekdays[wd - 1]) \(dd) \(months[mm - 1])"
    }

    /// A flight as the toast after adding names it: "Example Air 123, Sat 10 Jan".
    static func added(_ w: Watch) -> String {
        var n = name(w)
        // "XX 123" sold by Example Air: "Example Air 123"
        if let airline = w.schedule?.airline, !airline.isEmpty,
           let parts = w.schedule?.number?.split(separator: " "), parts.count == 2 {
            n = airline + " " + String(parts[1])
        }
        return shortDay(w.target.date).map { n + ", " + $0 } ?? n
    }
}

private extension String {
    var capitalizedFirst: String { isEmpty ? self : prefix(1).uppercased() + dropFirst() }
    var withStop: String { isEmpty ? self : self + "." }
}

// ---- how the rest of the app reaches the watches --------------------------------

private struct WatchTrackerKey: EnvironmentKey {
    static let defaultValue: WatchTracker? = nil
}
private struct WatchListKey: EnvironmentKey {
    static let defaultValue: WatchList? = nil
}

extension EnvironmentValues {
    /// The tracker, for a screen that may be shown where there is none (an
    /// aircraft's details in a preview): it then offers no watch buttons.
    var watchTracker: WatchTracker? {
        get { self[WatchTrackerKey.self] }
        set { self[WatchTrackerKey.self] = newValue }
    }
    var watchList: WatchList? {
        get { self[WatchListKey.self] }
        set { self[WatchListKey.self] = newValue }
    }
}

/// Everything the watches add to the main screen, as one modifier: the
/// tracker (made here, and handed down for the details and the chip), and
/// the sheet with the list, shown while `showing` is true.
struct WatchesHost: ViewModifier {
    @ObservedObject var viewModel: RadarViewModel
    @Binding var showing: Bool
    /// A flight added from the map's search: its page is opened.
    @Binding var added: UUID?
    @EnvironmentObject private var list: WatchList
    @StateObject private var tracker = WatchTracker()
    @State private var attached = false
    @AppStorage(Palette.storageKey) private var themeID = Palette.daylight.id

    func body(content: Content) -> some View {
        content
            .sheet(isPresented: $showing) {
                WatchesSheet(viewModel: viewModel, close: { showing = false })
                    .environmentObject(list)
                    .environmentObject(tracker)
                    .preferredColorScheme(Palette.named(themeID).dark ? .dark : .light)
            }
            .environmentObject(tracker)
            .environment(\.watchTracker, tracker)
            .environment(\.watchList, list)
            .onAppear {
                tracker.attach(list: list, model: viewModel)
                // before the first tick: what the radar told of meanwhile (#159)
                WatchListReporter.shared.attach(tracker)
                LastHeard.shared.attach(tracker)
                attached = true
                tapped(PushManager.shared.openWatch)
            }
            .onReceive(PushManager.shared.$openWatch) { tapped($0) }
            .onChange(of: added) { _, id in
                guard let id else { return }
                added = nil
                tracker.pageAsked = id
                // after the search has gone: one presentation at a time
                DispatchQueue.main.asyncAfter(deadline: .now() + 0.45) { showing = true }
            }
            // A flight's way against the turbulence forecast (#256). Not a
            // Timer: this view is made again with every poll, and a timer
            // of its own would start over each time.
            .task {
                while !Task.isCancelled {
                    TurbulenceWatch.shared.look(list.watches, model: viewModel)
                    // not before the list is there: a card with no flight goes
                    if attached { FlightCards.shared.look { tracker.current($0) } }
                    try? await Task.sleep(for: .seconds(15))
                }
            }
    }

    /// A watch alert was tapped: on the map when it can be shown there, else
    /// its page, else the list. Kept until the tracker has the list.
    private func tapped(_ tap: PushManager.WatchTap?) {
        guard attached, let tap else { return }
        showing = false
        // after any sheet has gone: one presentation at a time
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.45) {
            guard PushManager.shared.openWatch == tap else { return }
            PushManager.shared.openWatch = nil
            if case .watch(let id) = tap {
                if tracker.open(id) { return }
                if list.watches.contains(where: { $0.id == id }) { tracker.pageAsked = id }
            }
            showing = true
        }
    }
}

// ---- the banner and the chip -----------------------------------------------------

/// Under the top bar: a banner when a moment is reached, and a row for each
/// watched flight in the air (#259: there was one, for the first of them,
/// and nothing to go from one to the other with). A tap on a row follows
/// that flight; the followed one's row carries the cross, so it has no
/// chip of its own. The line under them is for all of them; the last button
/// on it folds the card to a badge with how many there are.
/// Styled as the follow chip, at the HUD's own sizes.
struct WatchChip: View {
    @ObservedObject var viewModel: RadarViewModel
    @Binding var showing: Bool
    /// A wall screen has no one there to press anything: the rows alone.
    let wall: Bool
    /// Puts these places in the part of the screen that is clear; `again`
    /// as they move.
    let show: (_ spots: [Coordinate], _ again: Bool) -> Void
    @ObservedObject private var turbulence = TurbulenceWatch.shared
    @EnvironmentObject private var tracker: WatchTracker
    @EnvironmentObject private var list: WatchList
    @Environment(\.horizontalSizeClass) private var sizeClass
    @Environment(\.accessibilityVoiceOverEnabled) private var voiceOver
    @AppStorage(Palette.storageKey) private var themeID = Palette.daylight.id

    @Environment(\.moveCards) private var move

    /// The card made small; kept until it is opened again.
    @AppStorage(Self.foldedKey) private var folded = false
    static let foldedKey = "stratoscan.flightsFolded"

    /// How long a banner stays, in seconds.
    static let bannerS = 12

    private var pal: Palette { Palette.named(themeID) }
    private var ui: CGFloat { sizeClass == .regular ? 1.4 : 1 }

    /// The most rows over the map; the rest are a line that opens the list.
    static let maxRows = 4
    /// How often the view of them all is brought up to date.
    static let togetherEveryS = 5

    private var flying: [Watch] { WatchWords.flying(list.watches) }
    /// The rows shown: the list's order, the followed one always among them.
    private func rows(_ all: [Watch]) -> [Watch] {
        guard all.count > Self.maxRows else { return all }
        let first = Array(all.prefix(Self.maxRows))
        guard let f = all.first(where: { WatchWords.isFollowed($0, viewModel.followHex) }),
              !first.contains(where: { $0.id == f.id }) else { return first }
        return first.dropLast() + [f]
    }
    /// Where each of them is, as drawn.
    private func spots(_ all: [Watch]) -> [Coordinate] {
        all.compactMap { w in
            guard let p = tracker.mark(of: w.id)?.position, p.count == 2 else { return nil }
            return Coordinate(lat: p[0], lon: p[1])
        }
    }

    var body: some View {
        VStack(spacing: 4) {
            if let banner = tracker.banner {
                bannerView(banner)
                    // Reduce Motion or not, it fades, as the follow chip does
                    .transition(.opacity)
            }
            let all = flying
            if !all.isEmpty {
                if folded && !wall { badge(all.count).transition(.opacity) } else { card(all).transition(.opacity) }
            }
            if tracker.removedNote { removedLine.transition(.opacity) }
        }
        .animation(.easeOut(duration: 0.2), value: tracker.banner)
        .animation(.easeOut(duration: 0.2), value: tracker.removedNote)
        .animation(.easeOut(duration: 0.2), value: folded)
        // They fly on: the view of them all goes with them, until it is moved.
        .task(id: viewModel.showingTogether) {
            while !Task.isCancelled, viewModel.showingTogether {
                try? await Task.sleep(for: .seconds(Self.togetherEveryS))
                if Task.isCancelled { return }
                let all = flying, at = spots(all)
                if all.count < 2 { viewModel.endTogether() } else if at.count > 1 { show(at, true) }
            }
        }
        .task(id: tracker.banner?.id) {
            guard let banner = tracker.banner else { return }
            if tracker.bannerTold?.id != banner.id {
                tracker.bannerTold = (banner.id, Self.bannerS)
                // a short tap for a moment; "is on the map" is quiet
                if banner.kind != .onTheMap { UIImpactFeedbackGenerator(style: .light).impactOccurred() }
                let detail = WatchWords.bannerDetail(banner, spoken: true)
                AccessibilityNotification.Announcement(WatchWords.bannerTitle(banner) + (detail.isEmpty ? "" : ". " + detail)).post()
            }
            // Its seconds are counted only while it can be seen: under a
            // sheet (the list, Settings, the logbook) it waits.
            var left = tracker.bannerTold?.left ?? Self.bannerS
            while left > 0 {
                try? await Task.sleep(for: .seconds(1))
                if Task.isCancelled { return }
                if !Self.covered { left -= 1 }
                tracker.bannerTold?.left = left
            }
            // With VoiceOver running it stays until dismissed.
            if !Task.isCancelled && !voiceOver && tracker.banner?.id == banner.id { tracker.dismissBanner() }
        }
    }

    /// Something is shown over the map (a sheet), so the line under the top
    /// bar is out of sight. A sheet at half height (an aircraft's details,
    /// #224) leaves it in sight.
    private static var covered: Bool {
        guard let window = UIApplication.shared.connectedScenes.compactMap({ $0 as? UIWindowScene })
            .flatMap(\.windows).first(where: { $0.isKeyWindow }),
              let over = window.rootViewController?.presentedViewController else { return false }
        guard over.sheetPresentationController != nil, over.presentedViewController == nil else { return true }
        return over.view.convert(over.view.bounds, to: nil).minY < window.bounds.height / 3
    }

    private func bannerView(_ b: WatchTracker.Banner) -> some View {
        let color = pal.follow
        let detail = WatchWords.bannerDetail(b)
        return HStack(spacing: 0) {
            Button {
                tracker.dismissBanner()
                // On the map when it can be shown there; else its page: a
                // flight that is over, or one that cannot be followed.
                if tracker.open(b.watch) {
                    showing = false
                } else if list.watches.contains(where: { $0.id == b.watch }) {
                    tracker.pageAsked = b.watch
                    showing = true
                }
            } label: {
                HStack(spacing: 8 * ui) {
                    Image(systemName: symbol(b))
                        .font(.system(size: 14 * ui, weight: .semibold))
                    VStack(alignment: .leading, spacing: 2) {
                        Text(WatchWords.bannerTitle(b))
                            .font(.system(size: 13 * ui, weight: .semibold))
                        if !detail.isEmpty {
                            Text(detail).font(.system(size: 12 * ui)).foregroundColor(pal.text)
                        }
                    }
                    .multilineTextAlignment(.leading)
                    .fixedSize(horizontal: false, vertical: true)
                }
                .padding(.leading, 14 * ui).padding(.vertical, 8 * ui)
                .frame(minHeight: 44 * ui)
                .contentShape(Rectangle())
            }
            .accessibilityLabel(WatchWords.bannerTitle(b) + ". " + WatchWords.bannerDetail(b, spoken: true))
            .accessibilityHint(tracker.canOpen(b.watch) ? "Shows it on the map" : "Opens its page")
            Button { tracker.dismissBanner() } label: {
                Image(systemName: "xmark")
                    .font(.system(size: 12 * ui, weight: .bold))
                    .frame(minWidth: 44 * ui, minHeight: 44 * ui)
                    .contentShape(Rectangle())
            }
            .accessibilityLabel("Dismiss")
        }
        .buttonStyle(.plain)
        .foregroundColor(color)
        .background(color.opacity(0.14), in: RoundedRectangle(cornerRadius: 14 * ui, style: .continuous))
        .background(pal.bg.opacity(0.92), in: RoundedRectangle(cornerRadius: 14 * ui, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 14 * ui, style: .continuous).stroke(color.opacity(0.75), lineWidth: 1.2))
        .padding(.horizontal, 16)
        .accessibilityElement(children: .contain)
    }

    private func symbol(_ b: WatchTracker.Banner) -> String {
        if case .added = b.kind { return "plus.circle" }
        guard case .moment(let fired) = b.kind else { return "scope" }
        switch fired.moment {
        case .tookOff: return "airplane.departure"
        case .landed: return "airplane.arrival"
        case .heard: return "antenna.radiowaves.left.and.right"
        case .near: return "scope"
        case .approach: return "airplane"
        }
    }

    private func card(_ all: [Watch]) -> some View {
        let color = pal.follow
        let shown = rows(all)
        let at = spots(all)
        let shape = RoundedRectangle(cornerRadius: 20 * ui, style: .continuous)
        let rows = VStack(spacing: 0) {
            ForEach(shown) { w in
                if w.id != shown.first?.id { line }
                row(w)
            }
            if !wall {
                line
                bar(rest: all.count - shown.count, at: at)
            }
        }
        .buttonStyle(.plain)
        .foregroundColor(color)
        .background(color.opacity(0.14), in: shape)
        .background(pal.bg.opacity(0.88), in: shape)
        .clipShape(shape)
        .overlay(shape.stroke(color.opacity(0.75), lineWidth: 1.2))
        // As wide as its words, up to the screen's: then they shrink. Never
        // wider, which put the cross off the edge of a phone.
        return ViewThatFits(in: .horizontal) {
            rows.fixedSize(horizontal: true, vertical: false)
            rows
        }
        .frame(maxWidth: .infinity)
        .padding(.horizontal, 16)
        .accessibilityElement(children: .contain)
    }

    private var line: some View { pal.follow.opacity(0.3).frame(height: 1) }

    /// For all of them, as on the radar's own screen: the list, the view of
    /// them all, the other aircraft away, and the card itself.
    private func bar(rest: Int, at: [Coordinate]) -> some View {
        let far = viewModel.togetherTooFar
        let on = viewModel.showingTogether && !far
        return HStack(spacing: 0) {
            words(rest > 0 ? "\(rest) more" : "My flights") { showing = true }
                .accessibilityLabel(rest > 0 ? "My flights, \(rest) more" : "My flights")
                .accessibilityHint("Opens \(WatchWords.listTitle)")
            if at.count > 1 {
                divider
                words(far ? "Too far apart" : WatchWords.together(at.count, shown: on)) {
                    viewModel.selectedHex = nil
                    show(at, false)
                }
                .accessibilityLabel(WatchWords.together(at.count, shown: on, tooFar: far))
                .accessibilityAddTraits(on ? .isSelected : [])
            }
            divider
            icon(viewModel.othersHidden ? "eye.slash" : "eye") { viewModel.toggleOthers() }
                .accessibilityLabel(viewModel.othersHidden ? "Show other aircraft" : "Hide other aircraft")
            divider
            icon("chevron.up") { folded = true }
                .accessibilityLabel("Make this smaller")
                .accessibilityAction(named: move.name) { move.act() }
        }
        .frame(height: 44 * ui)
    }

    private var divider: some View { pal.follow.opacity(0.3).frame(width: 1) }

    private func words(_ text: String, _ action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Text(text)
                .font(.system(size: 12 * ui, weight: .semibold))
                .lineLimit(1).minimumScaleFactor(0.7)
                .padding(.horizontal, 12 * ui)
                .frame(maxWidth: .infinity, maxHeight: .infinity)
                .contentShape(Rectangle())
        }
    }

    private func icon(_ symbol: String, _ action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Image(systemName: symbol)
                .font(.system(size: 14 * ui, weight: .semibold))
                .frame(width: 44 * ui)
                .frame(maxHeight: .infinity)
                .contentShape(Rectangle())
        }
    }

    /// Folded: how many there are, and the way back.
    private func badge(_ n: Int) -> some View {
        Button { folded = false } label: {
            Label("\(n)", systemImage: "airplane")
                .font(.system(size: 12 * ui, weight: .semibold))
                .padding(.horizontal, 10 * ui)
                .frame(minWidth: 48 * ui, minHeight: 28 * ui)
                .background(pal.follow.opacity(0.14), in: Capsule())
                .background(pal.bg.opacity(0.88), in: Capsule())
                .overlay(Capsule().stroke(pal.follow.opacity(0.75), lineWidth: 1.2))
                // drawn smaller than it can be tapped
                .frame(minWidth: 48 * ui, minHeight: 44 * ui)
                .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .foregroundColor(pal.follow)
        .accessibilityLabel("\(n == 1 ? "1 flight" : "\(n) flights") tracked")
        .accessibilityHint(n == 1 ? "Shows it" : "Shows them")
        .accessibilityAction(named: move.name) { move.act() }
    }

    /// One flight: its name, when it lands, and for the followed one the
    /// cross that ends the follow.
    private func row(_ w: Watch) -> some View {
        let mark = tracker.mark(of: w.id)
        let followed = WatchWords.isFollowed(w, viewModel.followHex)
        let centred = followed && viewModel.followCentred
        let estimated = w.matched?.state == .estimated
        let now = WatchList.now()
        return HStack(spacing: 0) {
            Button { tapped(w, centred: centred) } label: {
                HStack(spacing: 10 * ui) {
                    Image(systemName: followed ? "scope" : "airplane")
                        .font(.system(size: 14 * ui, weight: .semibold))
                        .frame(width: 18 * ui)
                    VStack(alignment: .leading, spacing: 1) {
                        Text(WatchWords.name(w)).font(.system(size: 13 * ui, weight: .bold))
                        Text(WatchWords.chip(w, mark: mark)).font(.system(size: 12 * ui)).foregroundColor(pal.text)
                        if let rough = turbulence.next(w.id, now: now) {
                            Text(rough).font(.system(size: 11 * ui)).foregroundColor(pal.text)
                        }
                    }
                    .lineLimit(1).minimumScaleFactor(0.7)
                    .padding(.vertical, 5 * ui)
                    Spacer(minLength: 0)
                }
                .opacity(estimated ? 0.75 : 1)
                .padding(.leading, 14 * ui).padding(.trailing, (followed && !wall ? 4 : 14) * ui)
                .frame(minHeight: 44 * ui)
                .contentShape(Rectangle())
            }
            .accessibilityLabel([(followed ? "Following " : "")
                                 + WatchWords.spoken(w, status: tracker.status[w.id], mark: mark, hasRadar: viewModel.hasRadar, now: now),
                                 turbulence.next(w.id, now: now, spoken: true)].compactMap { $0 }.joined(separator: " "))
            .accessibilityHint(centred ? "Shows its details" : tracker.canOpen(w.id) ? "Follows it on the map" : "Opens its page")
            if followed && !wall { StopFollowButton(viewModel: viewModel, ui: ui, name: WatchWords.name(w)) }
        }
        .background(followed ? pal.follow.opacity(0.14) : .clear)
    }

    /// On a row: that flight followed, the view on it. Again on the one the
    /// view is on: its details. One that can't be shown opens its page.
    private func tapped(_ w: Watch, centred: Bool) {
        if centred { viewModel.selectedHex = viewModel.followHex; return }
        guard tracker.canOpen(w.id) else {
            tracker.pageAsked = w.id
            showing = true
            return
        }
        viewModel.selectedHex = nil
        tracker.follow(w.id)
    }

    private var removedLine: some View {
        Button { tracker.dismissRemovedNote() } label: {
            Label(WatchWords.removed, systemImage: "xmark.circle")
                .font(.system(size: 12 * ui))
                .multilineTextAlignment(.leading)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.horizontal, 14 * ui).padding(.vertical, 8 * ui)
                .frame(minHeight: 44 * ui)
                .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .foregroundColor(pal.text)
        .background(pal.bg.opacity(0.92), in: RoundedRectangle(cornerRadius: 14 * ui, style: .continuous))
        .overlay(RoundedRectangle(cornerRadius: 14 * ui, style: .continuous).stroke(pal.textDim.opacity(0.5), lineWidth: 1))
        .padding(.horizontal, 16)
        .accessibilityHint("Dismisses this")
    }
}

/// One piece of the airline's news (a delay, a later landing, a new gate, a
/// cancellation): in the list and on the flight's page only.
private struct WatchNewsRow: View {
    let news: WatchTracker.News

    var body: some View {
        let detail = WatchWords.changeDetail(news.change, schedule: news.schedule)
        VStack(alignment: .leading, spacing: 3) {
            Label(WatchWords.changeTitle(news.name, news.change), systemImage: Self.symbol(news.change)).font(.headline)
            if !detail.isEmpty { Text(detail).font(.subheadline).foregroundColor(.secondary) }
        }
        .accessibilityElement(children: .combine)
    }

    static func symbol(_ c: FlightSearch.Change) -> String {
        switch c {
        case .delayed, .landsLate: return "clock"
        case .gateChange: return "door.left.hand.open"
        case .cancelled: return "xmark.circle"
        }
    }
}

// ---- the list --------------------------------------------------------------------

private enum WatchRoute: Hashable {
    /// "Add a flight": by its number or by its route (SearchView.swift).
    case add
    case find(SearchPage)
    /// "Add without checking": the form, with what was typed and the day.
    case addTyped(String, String?)
    /// "Change alerts and add a note": the form, filled in from a search's
    /// result (WatchesSheet.prefill).
    case addPrefilled
    /// The search (FlightSearchView), with what to search for first.
    case search(String, String?)
    case page(UUID)
    case edit(UUID)
    case pick(UUID)
}

/// "My flights and aircraft": ordinary rows, in Dynamic Type.
private struct WatchesSheet: View {
    @ObservedObject private var turbulence = TurbulenceWatch.shared
    @ObservedObject var viewModel: RadarViewModel
    @ObservedObject private var alerts = WatchListReporter.shared
    let close: () -> Void
    @EnvironmentObject private var list: WatchList
    @EnvironmentObject private var tracker: WatchTracker
    @State private var path: [WatchRoute] = []
    /// A change that was not saved, said at the top of the list.
    @State private var failed: String?
    /// The result "Change alerts and add a note" opens the form with.
    @State private var prefill: WatchFlightForm.Prefill?
    /// The flights just added, with Undo; and when they were.
    @State private var toast: (ids: [UUID], text: String, at: Date)?
    /// The watches in the list when "Add a flight" was opened: what is new
    /// since is what Undo takes back.
    @State private var before: Set<UUID> = []
    /// Rows that offer "Undo add" until the sheet is next opened.
    @State private var undoable: Set<UUID> = []
    @State private var highlighted: UUID?
    /// The radar's flight that is about to be taken off everywhere.
    @State private var asking: Watch?
    @Environment(\.accessibilityVoiceOverEnabled) private var voiceOver
    @Environment(\.accessibilitySwitchControlEnabled) private var switchControl

    var body: some View {
        NavigationStack(path: $path) {
            List {
                if let banner = tracker.banner {
                    // The banner on the map is under this sheet: the same
                    // words here, where the person is looking.
                    Section {
                        VStack(alignment: .leading, spacing: 3) {
                            Text(WatchWords.bannerTitle(banner)).font(.headline)
                            let detail = WatchWords.bannerDetail(banner)
                            if !detail.isEmpty { Text(detail).font(.subheadline).foregroundColor(.secondary) }
                        }
                        .accessibilityElement(children: .combine)
                        Button("OK") { tracker.dismissBanner() }
                    }
                }
                WatchAwaySection()
                if alerts.picking(for: list.watches) { Section { WatchRadarPick() } }
                if !tracker.news.isEmpty {
                    // The airline's news (AeroDataBox): here and on the
                    // flight's page only, never over the map.
                    Section {
                        ForEach(tracker.news.reversed()) { n in WatchNewsRow(news: n) }
                        Button("OK") { tracker.dismissNews() }
                    } header: {
                        Text("From the airline")
                    } footer: {
                        VStack(alignment: .leading, spacing: 4) {
                            Link(WatchWords.credit, destination: URL(string: WatchWords.creditURL)!).font(.caption)
                            Text(WatchWords.notForNavigation).font(.caption2)
                        }
                    }
                }
                if let failed {
                    Section { Text(failed).foregroundColor(.red) }
                }
                if let toast {
                    // Stays until the next action, and at least 10 s.
                    Section {
                        HStack {
                            Text(toast.text)
                            Spacer()
                            Button("Undo") { undo(toast.ids) }
                                .buttonStyle(.borderless)
                        }
                        .frame(minHeight: 44)
                    }
                }
                if tracker.removedNote {
                    Section {
                        Text(WatchWords.removed).font(.callout)
                        Button("OK") { tracker.dismissRemovedNote() }
                    }
                }
                if list.watches.isEmpty {
                    Section { Text(alerts.covering ? WatchAlertWords.empty : WatchWords.empty).foregroundColor(.secondary) }
                }
                ForEach(0..<WatchWords.sections.count, id: \.self) { i in
                    let rows = rows(i)
                    if !rows.isEmpty {
                        Section(WatchWords.sections[i]) {
                            ForEach(rows) { w in
                                row(w).listRowBackground(highlighted == w.id ? Color.accentColor.opacity(0.12) : nil)
                            }
                        }
                    }
                }
                Section {
                    Button { openAdd() } label: { Label(WatchWords.addFlight, systemImage: "plus") }
                        .disabled(list.readOnly)
                } footer: {
                    VStack(alignment: .leading, spacing: 6) {
                        if list.readOnly { Text(WatchWords.newerFile) }
                        Text(WatchWords.turbulence)
                        if alerts.covering { Text(WatchAlertWords.flightHeard) } else { Text(WatchWords.foot) }
                        // a new or restored phone starts with an empty list (the #150 review, F14)
                        if alerts.saved.running {
                            Text(alerts.showsSaved ? WatchAlertWords.keptShown : WatchAlertWords.kept)
                            if alerts.changeNotSent { Text(WatchAlertWords.changeNotSent) }
                        } else if alerts.saved.withdrawal != nil {
                            // turned off, and the relay may still have the copy
                            Text(WatchAlertWords.ending)
                        } else {
                            Text(WatchWords.keptHere)
                        }
                        // the rows show the airline's times: their credit (terms 5.4)
                        if list.watches.contains(where: { $0.schedule != nil || $0.lookup != nil }) {
                            Link(WatchWords.credit, destination: URL(string: WatchWords.creditURL)!)
                                .font(.caption)
                            Text(WatchWords.notForNavigation).font(.caption2)
                        }
                    }
                }
            }
            .navigationTitle(WatchWords.listTitle)
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .confirmationAction) { Button("Done") { close() } } }
            .navigationDestination(for: WatchRoute.self) { route in
                switch route {
                case .add:
                    SearchChoices(adding: true) { WatchRoute.find($0) }
                case .find(let page):
                    SearchPageView(viewModel: viewModel, page: page, adding: true, open: { path.append(.find($0)) },
                                   follow: { hex in onMap { viewModel.showOnMap(hex) } },
                                   showAircraft: { item in onMap { viewModel.showFound(item) } }, added: took)
                case .addTyped(let typed, let day):
                    WatchFlightForm(viewModel: viewModel, editing: nil, done: { path.removeAll() },
                                    startTyped: typed, startDay: day, added: took)
                case .addPrefilled:
                    if let prefill {
                        WatchFlightForm(viewModel: viewModel, editing: nil, done: { path.removeAll() },
                                        prefill: prefill, added: took)
                    } else {
                        Text("This is no longer in your list.").foregroundColor(.secondary)
                    }
                case .search(let typed, let day):
                    searchScreen(typed, day)
                case .edit(let id):
                    if let w = list.watches.first(where: { $0.id == id }) {
                        WatchFlightForm(viewModel: viewModel, editing: w, done: { if !path.isEmpty { path.removeLast() } })
                    } else {
                        Text("This is no longer in your list.").foregroundColor(.secondary)
                    }
                case .page(let id):
                    WatchPage(viewModel: viewModel, id: id, path: $path, show: show)
                case .pick(let id):
                    WatchPick(id: id, done: { if !path.isEmpty { path.removeLast() } })
                }
            }
            // a banner's tap that could not show its flight on the map
            .onAppear { takePage() }
            .onChange(of: tracker.pageAsked) { _, _ in takePage() }
            // when the radar last heard the aircraft in the list
            .task { await LastHeard.shared.look() }
            // whether this phone may look up flight times (at most every 10 minutes)
            .task { await viewModel.flightClient.refreshStatus() }
            // whether the radar has collected the list (#159)
            // and what was added or removed at its screen (#212)
            .onChange(of: path.isEmpty) { _, back in if back { Task { await askRadar() } } }
            .modifier(RemoveEverywhere(asking: $asking) { delete($0) })
        }
        // on the stack, so that it goes on while a flight's page is open
        .task {
            await askRadar()
            // then by the app's own minute, which asks once however many ask it
            while !Task.isCancelled {
                try? await Task.sleep(for: .seconds(WatchListReporter.lookEveryS))
                if !Task.isCancelled, UIApplication.shared.applicationState != .background { await alerts.lookWhileOpen() }
            }
        }
        .modifier(ShowSavedQuestion(clear: asking == nil))
    }

    private func askRadar() async {
        if alerts.offered, alerts.saved.running, UIApplication.shared.applicationState != .background { await alerts.look(unit: nil) }
    }

    /// The search, with what to search for first.
    private func searchScreen(_ typed: String, _ day: String?) -> some View {
        FlightSearchView(viewModel: viewModel, initial: typed, initialDay: day,
                         withoutChecking: { typed, day in path.append(.addTyped(typed, day)) },
                         changeAndAdd: { leg, answer, role in
                             prefill = .init(leg: leg, answer: answer, role: role)
                             path.append(.addPrefilled)
                         },
                         added: took,
                         open: { id in path = [.page(id)] },
                         showAircraft: { item in onMap { viewModel.showFound(item) } })
    }

    /// Close the sheet, then show something on the map.
    private func onMap(_ show: @escaping () -> Void) {
        close()
        // after this sheet has gone: one presentation at a time
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.45, execute: show)
    }

    /// "Add a flight": the map's search without the place, which ends in the
    /// form; the same on every phone. With `FlightSearch.looksUpTimes` on, the search with the airline's
    /// times where they can be looked up; decided here, once each time it is
    /// opened, so the screen never swaps while it is open.
    private func openAdd() {
        endToast()
        before = Set(list.watches.map(\.id))
        if FlightSearch.looksUpTimes && viewModel.flightClient.available {
            path.append(.search("", nil))
        } else {
            path.append(.add)
        }
    }

    /// A flight was added from the search or the form: back to the list,
    /// with the new rows marked and Undo.
    private func took(_ id: UUID) {
        // new since "Add a flight" was opened, and made just now
        let now = WatchList.now()
        let ids = list.watches.filter { $0.id == id || ($0.fromRadar == nil && !before.contains($0.id) && $0.created >= now - 120) }.map(\.id)
        let new = ids.contains(id) ? ids : ids + [id]
        path.removeAll()
        highlighted = id
        undoable.formUnion(new)
        guard let w = list.watches.first(where: { $0.id == id }) else { return }
        let text = new.count > 1 ? "Added \(WatchWords.name(w)), \(new.count) flights" : "Added \(WatchWords.added(w))"
        toast = (new, text, Date())
        AccessibilityNotification.Announcement(text).post()
    }

    /// Take back what was just added. Nothing is shown as gone that was not.
    private func undo(_ ids: [UUID]) {
        for id in ids { list.remove(id) }
        let still = ids.contains { id in list.watches.contains { $0.id == id } }
        failed = still ? (list.readOnly ? WatchWords.newerFile : WatchWords.notSaved) : nil
        undoable.subtract(ids)
        Task { await askRadar() }       // the radar's own, which it stood for
        toast = nil
        highlighted = nil
    }

    /// The person's next action ends the toast, but not before 10 s; with
    /// VoiceOver or Switch Control only the next action does.
    private func endToast() {
        guard let shown = toast else { return }
        let left = 10 - Date().timeIntervalSince(shown.at)
        if voiceOver || switchControl || left <= 0 { toast = nil; return }
        Task { @MainActor in
            try? await Task.sleep(for: .seconds(left))
            if toast?.at == shown.at { toast = nil }
        }
    }

    private func takePage() {
        guard let id = tracker.pageAsked else { return }
        tracker.pageAsked = nil
        if list.watches.contains(where: { $0.id == id }) { path = [.page(id)] }
    }

    /// The rows of one section. "Aircraft" is there only with the tail
    /// watches switched on, or when the list already holds one (so nothing
    /// kept on the phone is out of sight).
    private func rows(_ section: Int) -> [Watch] {
        // In time order, earliest first (Watch.chronological).
        let rows = list.watches.filter { WatchWords.section($0) == section }.sorted(by: Watch.chronological)
        if section == 3 && !WatchTracker.tailWatches && rows.isEmpty { return [] }
        return rows
    }

    private func hasPosition(_ w: Watch) -> Bool {
        if tracker.mark(of: w.id)?.position != nil { return true }
        return w.target.kind == .flight && w.matched?.hex != nil && w.matched?.last != nil
    }

    /// Every row has one tap: a flight or aircraft with a position is
    /// followed on the map; a flight the rules are unsure of asks which one
    /// it is; anything else opens its page.
    private func tap(_ w: Watch) {
        endToast()
        if case .doubtful = tracker.status[w.id] { path.append(.pick(w.id)); return }
        if shows(w) { show(w.id) } else { path.append(.page(w.id)) }
    }

    /// Whether a tap shows it on the map: it has a position, is not over,
    /// and can be followed from there (not with the network off and the
    /// aircraft in no answer the app has).
    private func shows(_ w: Watch) -> Bool {
        hasPosition(w) && !WatchWords.ended(w) && tracker.canOpen(w.id)
    }

    /// Close the sheet, follow it, open its details.
    private func show(_ id: UUID) {
        close()
        // after this sheet has gone: one presentation at a time
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.45) { tracker.open(id) }
    }

    /// Delete a row. Nothing is shown as gone that was not.
    private func delete(_ w: Watch) {
        endToast()
        failed = !alerts.takeOff(w, from: list) ? (list.readOnly ? WatchWords.newerFile : WatchWords.notSaved) : nil
    }

    private func row(_ w: Watch) -> some View {
        Button { tap(w) } label: {
            // The map's marks are not published: the line is read again
            // every few seconds.
            TimelineView(.periodic(from: .now, by: 5)) { _ in
                let status = tracker.status[w.id]
                let mark = tracker.mark(of: w.id)
                let now = WatchList.now()
                VStack(alignment: .leading, spacing: 3) {
                    Text(WatchWords.title(w)).font(.headline).foregroundColor(.primary)
                    Text(WatchWords.line(w, status: status, mark: mark, hasRadar: viewModel.hasRadar, now: now, asked: alerts.asks(w)))
                        .font(.subheadline).foregroundColor(.secondary)
                        .multilineTextAlignment(.leading)
                    if let added = alerts.addedOn(w) { Text(added).font(.subheadline).foregroundColor(.secondary) }
                    if let rough = turbulence.next(w.id, now: now) {
                        Text(rough).font(.subheadline).foregroundColor(.secondary).multilineTextAlignment(.leading)
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .contentShape(Rectangle())
                .accessibilityElement(children: .ignore)
                .accessibilityLabel([WatchWords.spoken(w, status: status, mark: mark, hasRadar: viewModel.hasRadar, now: now, asked: alerts.asks(w)), alerts.addedOn(w),
                                     turbulence.next(w.id, now: now, spoken: true)].compactMap { $0 }.joined(separator: " "))
            }
        }
        .buttonStyle(.plain)
        .accessibilityHint(hint(w))
        .swipeActions(edge: .trailing) {
            if !list.readOnly {
                if w.fromRadar == nil {
                    Button("Delete", role: .destructive) { delete(w) }
                } else {
                    // not "destructive": the row stays until the answer
                    Button("Delete") { endToast(); asking = w }.tint(.red)
                }
                if undoable.contains(w.id) { Button("Undo add") { undo([w.id]) } }
            }
        }
        .accessibilityActions {
            if undoable.contains(w.id) && !list.readOnly { Button("Undo add") { undo([w.id]) } }
        }
    }

    private func hint(_ w: Watch) -> String {
        if case .doubtful = tracker.status[w.id] { return "Asks which aircraft is your flight" }
        return shows(w) ? "Follows it on the map and shows its details" : "Opens its page"
    }
}

/// Asked before a flight or an aircraft added at the radar is taken off: it goes from the
/// radar and every phone (#212).
private struct RemoveEverywhere: ViewModifier {
    @Binding var asking: Watch?
    let remove: (Watch) -> Void

    func body(content: Content) -> some View {
        content.alert(asking.map { WatchAlertWords.removeTitle(WatchWords.name($0)) } ?? "",
                      isPresented: Binding(get: { asking != nil }, set: { if !$0 { asking = nil } }), presenting: asking) { w in
            Button(WatchAlertWords.removeYes, role: .destructive) { remove(w) }
            Button("Cancel", role: .cancel) {}
        } message: { w in
            Text(WatchAlertWords.removeNote(WatchListReporter.shared.radarName(of: w)))
        }
    }
}

// ---- one flight's, or one aircraft's, page ---------------------------------------

private struct WatchPage: View {
    @ObservedObject var viewModel: RadarViewModel
    @ObservedObject private var alerts = WatchListReporter.shared
    @ObservedObject private var turbulence = TurbulenceWatch.shared
    @ObservedObject private var cards = FlightCards.shared
    let id: UUID
    @Binding var path: [WatchRoute]
    /// Close the sheet and follow it on the map.
    let show: (UUID) -> Void
    @EnvironmentObject private var list: WatchList
    @EnvironmentObject private var tracker: WatchTracker
    @State private var confirmDelete = false
    /// Set when it is the radar's own that is about to be taken off.
    @State private var asking: Watch?
    /// What the last tap on this page came to, when that needs saying.
    @State private var failed: String?
    @State private var lookedNote: String?
    /// A "Tell me when it" switch that was not saved: said under the switches.
    @State private var switchFailed: String?

    private var watch: Watch? { list.watches.first { $0.id == id } }
    private var notSaved: String { list.readOnly ? WatchWords.newerFile : WatchWords.notSaved }

    /// One "Tell me when it" switch, saved at once the way Edit saves: that
    /// moment on or off, the role, note, day and route as they were.
    private func turn(_ m: Watch.Moment, on: Bool) {
        guard var w = watch else { return }
        w.moments = WatchForm.turned(w.moments, m, on: on)
        saved(w)
    }

    /// The switch for the airline's times, saved at once.
    private func turnTimes(on: Bool) {
        guard var w = watch else { return }
        w.scheduleAlerts = on
        saved(w)
    }

    /// Told about with the app closed, or not (#159): saved at once.
    private func turnClosed(on: Bool) {
        guard var w = watch else { return }
        w.alertsClosed = on ? nil : false
        saved(w)
    }

    /// Shown on the radar's screen, or private (#168): saved at once.
    private func turnShown(on: Bool) {
        guard var w = watch else { return }
        w.showOnRadar = on
        saved(w)
    }

    /// Nothing is shown as saved that was not: the switch goes back, and
    /// why is said under it and read out.
    private func saved(_ w: Watch) {
        if tracker.edited(w) {
            switchFailed = nil
        } else {
            switchFailed = notSaved
            AccessibilityNotification.Announcement(notSaved).post()
        }
    }

    /// Remove it and go back. Nothing is shown as gone that was not.
    private func remove(_ w: Watch) {
        if !alerts.takeOff(w, from: list) {
            failed = notSaved
        } else if !path.isEmpty {
            path.removeLast()
        }
    }

    var body: some View {
        Group {
            if let w = watch {
                TimelineView(.periodic(from: .now, by: 5)) { _ in page(w) }
            } else {
                Text("This is no longer in your list.").foregroundColor(.secondary)
            }
        }
        .navigationTitle(watch.map(WatchWords.name) ?? WatchWords.listTitle)
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            if let w = watch, w.target.kind == .flight, w.fromRadar == nil, !list.readOnly {
                ToolbarItem(placement: .primaryAction) { Button("Edit") { path.append(.edit(w.id)) } }
            }
        }
        .onAppear { centreMap() }
    }

    /// The map behind: on the origin for a flight not found yet, on where
    /// it ended for one that is over. A follow is left alone, and so is the
    /// demo, which has aircraft only where it was recorded.
    private func centreMap() {
        guard let w = watch, w.target.kind == .flight, viewModel.followHex == nil, !viewModel.isDemo else { return }
        let m = w.matched
        var at: [Double]?
        var code: String?
        if WatchWords.ended(w) {
            at = m?.last.map { [$0.lat, $0.lon] } ?? m?.destinationPos
            code = m?.destination
        } else if m?.hex == nil {
            at = m?.originPos
            code = m?.origin
        }
        guard let at, at.count == 2 else { return }
        viewModel.goTo(Place(coordinate: Coordinate(lat: at[0], lon: at[1]),
                             name: code.flatMap { AirportTable.byCode($0) }?.place.name ?? code))
    }

    @ViewBuilder private func page(_ w: Watch) -> some View {
        let status = tracker.status[w.id]
        let mark = tracker.mark(of: w.id)
        let now = WatchList.now()
        List {
            Section {
                Text(WatchWords.line(w, status: status, mark: mark, hasRadar: viewModel.hasRadar, now: now, asked: alerts.asks(w)))
                if case .beforeWindow(let t) = status {
                    LabeledContent("Looking starts", value: WatchWords.dayAndClock(t) + " your time")
                }
                if case .doubtful = status {
                    Button(WatchWords.askPick) { path.append(.pick(w.id)) }
                }
                if mark?.position != nil, !WatchWords.ended(w), tracker.canOpen(w.id) {
                    Button("Show on the map") { show(w.id) }
                }
                if cards.on.contains(w.id) {
                    Button(WatchWords.cardOff) { cards.stop(w.id) }
                } else if FlightCard.offered(w) {
                    Button(WatchWords.cardOn) { cards.start(tracker.current(w.id) ?? w) }
                    if let why = cards.refused[w.id] { Text(why == .off ? WatchWords.cardsOff : WatchWords.cardsFull).font(.footnote).foregroundColor(.secondary) }
                }
            }
            if let ahead = turbulence.ahead[w.id] {
                Section {
                    ForEach(TurbulenceWords.lines(ahead, now: now), id: \.self) { Text($0) }
                } header: {
                    Text("Turbulence ahead")
                } footer: {
                    Text(TurbulenceWords.source(ahead))
                }
            }
            if w.target.kind == .flight { flight(w) } else { aircraft(w) }
            Section {
                Button("Delete", role: .destructive) { if w.fromRadar == nil { confirmDelete = true } else { asking = w } }
                    .disabled(list.readOnly)
            } footer: {
                VStack(alignment: .leading, spacing: 6) {
                    if list.readOnly { Text(WatchWords.newerFile) }
                    if let failed { Text(failed).foregroundColor(.red) }
                }
            }
        }
        // what the airline said has been read here
        .onDisappear {
            tracker.dismissNews(of: w.id)
            tracker.sawCallsignNews(w.id)
        }
        .confirmationDialog("Delete \(WatchWords.name(w))?", isPresented: $confirmDelete, titleVisibility: .visible) {
            Button("Delete", role: .destructive) { remove(w) }
            Button("Cancel", role: .cancel) {}
        }
        .modifier(RemoveEverywhere(asking: $asking) { remove($0) })
    }

    /// The airline's times, above the route (the design's 3.9). The lookup
    /// never gives an aircraft's address: a registration comes only from a
    /// real match at the radar.
    @ViewBuilder private func times(_ w: Watch) -> some View {
        let now = WatchList.now()
        let airlineNews = tracker.news.filter { $0.watch == w.id }
        if let s = w.schedule {
            Section {
                // the airline's news for this flight: here, never over the map
                ForEach(airlineNews.reversed()) { n in WatchNewsRow(news: n) }
                if let cs = tracker.callsignNews[w.id] {
                    Text("Air traffic control calls it \(cs).").font(.callout)
                }
                if s.notFoundAt != nil {
                    Text(WatchWords.notInSchedule)
                    Button("Search again") { path.append(.search(w.target.number ?? "", w.target.date)) }
                }
                let said = FlightSearch.Words.status(s, now: now)
                if !said.words.isEmpty {
                    Label(said.words, systemImage: said.symbol)
                }
                endRow("Departs", s.from, start: s.from, from: s.departs, gateOnly: true)
                endRow("Arrives", s.to, start: s.from, from: s.departs, gateOnly: false)
                if let model = s.model, !model.isEmpty { LabeledContent("Aircraft", value: model) }
                if s.from.live != true || s.to.live != true {
                    Text(WatchWords.notLive).font(.footnote).foregroundColor(.secondary)
                }
                Text(WatchWords.upToDate(s.fetchedAt, next: FlightSearch.nextCheck(w, now: now), now: now))
                    .font(.footnote).foregroundColor(.secondary)
                // always there; the tracker keeps it to one ask in five minutes
                Button("Check again") { tracker.checkAgain(w.id) }
            } header: {
                Text("Times")
            } footer: {
                VStack(alignment: .leading, spacing: 4) {
                    Link(WatchWords.credit, destination: URL(string: WatchWords.creditURL)!).font(.caption)
                    Text(WatchWords.notForNavigation).font(.caption2)
                }
            }
        } else if w.lookup?.result == "far" {
            Section("Times") { Text(WatchWords.farAhead).foregroundColor(.secondary) }
        }
    }

    /// One end: the time (the scheduled one struck through when changed,
    /// never an arrow between them), the day when it is another, and the
    /// terminal, gate and belt when given.
    @ViewBuilder private func endRow(_ title: String, _ e: Watch.Schedule.End, start: Watch.Schedule.End, from: Int?,
                                     gateOnly: Bool) -> some View {
        if let now = e.revised ?? e.sched {
            let shift = from.map { FlightSearch.Words.dayShift(now, from: $0, end: e, start: start) } ?? 0
            let place = [e.terminal.map { "Terminal \($0)" }, e.gate.map { "Gate \($0)" },
                         gateOnly ? nil : e.belt.map { "Belt \($0)" }].compactMap { $0 }
            VStack(alignment: .leading, spacing: 2) {
                Text(title + ", " + WatchWords.city(e)).font(.subheadline).foregroundColor(.secondary)
                HStack(spacing: 6) {
                    if let sched = e.sched, e.revised != nil, e.revised != sched {
                        Text(FlightSearch.Words.time(sched, end: e)).strikethrough().foregroundColor(.secondary)
                    }
                    Text(FlightSearch.Words.time(now, end: e)).font(.headline)
                    if shift != 0 { Text(shift > 0 ? "+\(shift)" : "\u{2212}\(-shift)").font(.caption) }
                }
                if let yours = FlightSearch.Words.yourTime(now, end: e, phone: .current) {
                    Text(yours).font(.footnote).foregroundColor(.secondary)
                }
                if !place.isEmpty { Text(place.joined(separator: " · ")).font(.footnote) }
            }
            .accessibilityElement(children: .ignore)
            .accessibilityLabel([title, WatchWords.city(e), WatchWords.spokenTime(e) ?? "", place.joined(separator: ", ")]
                .filter { !$0.isEmpty }.joined(separator: ", "))
        }
    }

    @ViewBuilder private func flight(_ w: Watch) -> some View {
        let m = w.matched
        times(w)
        Section {
            LabeledContent("Flight number", value: WatchWords.name(w))
            if let cs = w.target.callsign {
                LabeledContent("Air traffic control calls it", value: cs)
            }
            LabeledContent("From", value: WatchWords.airport(code: m?.origin))
            LabeledContent("To", value: WatchWords.airport(code: m?.destination))
            if m?.routeUnconfirmed == true {
                Text("The route does not fit where the aircraft is, so no path is drawn.")
                    .font(.footnote).foregroundColor(.secondary)
            }
            LabeledContent("Date", value: WatchWords.dayShown(w.target.date) + ", " + WatchWords.dateIs(w.target.dateIs ?? .departure))
            if let role = w.role { LabeledContent("Why", value: WatchWords.role(role)) }
            if let note = w.note, !note.isEmpty { LabeledContent("Note (stays on this phone)", value: note) }
            if let added = alerts.addedOn(w) { Text(added).foregroundColor(.secondary) }
        }
        // The same switches as Edit, each saved as it is turned: off for a
        // newer build's list and for a flight that is over.
        let locked = list.readOnly || WatchWords.ended(w)
        Section {
            ForEach(WatchForm.offered(hasRadar: viewModel.hasRadar), id: \.self) { m in
                Toggle(WatchWords.moment(m), isOn: Binding(get: { w.moments.contains(m) }, set: { turn(m, on: $0) }))
                    .disabled(locked)
                    .accessibilityLabel("Tell me when it " + WatchWords.moment(m))
            }
            // as Edit offers it: for a flight with the airline's times
            if w.schedule != nil {
                Toggle(WatchWords.timesSwitch, isOn: Binding(get: { w.scheduleAlerts ?? ((w.role ?? .following) != .following) },
                                                             set: { turnTimes(on: $0) }))
                    .disabled(locked)
            }
        } header: {
            Text("Tell me when it")
        } footer: {
            VStack(alignment: .leading, spacing: 6) {
                if w.fromRadar != nil { Text(WatchAlertWords.addedNote) }
                if !alerts.covering { Text(WatchWords.onScreenOnly) }
                if let switchFailed { Text(switchFailed).foregroundColor(.red) }
            }
        }
        WatchClosedSection(watch: w, locked: locked, turn: { turnClosed(on: $0) })
        // the radar's own is on its screen whatever is said here
        if w.fromRadar == nil { WatchShownSection(watch: w, locked: locked, turn: { turnShown(on: $0) }) }
        Section {
            // only where it can do something: for a flight not found yet,
            // with the network or its route to ask
            if !WatchWords.ended(w), tracker.canLookAgain(w.id) {
                Button("Look again") {
                    lookedNote = tracker.lookAgain(w.id) ? WatchWords.lookingAgain : WatchWords.lookedLately
                }
                if let lookedNote { Text(lookedNote).font(.footnote).foregroundColor(.secondary) }
            }
            if m?.hex != nil, !WatchWords.ended(w) {
                // the wrong aircraft was matched: it is turned down, and
                // the flight is looked for again
                Button("Not this aircraft") { failed = tracker.reject(w.id) ? nil : notSaved }
                    .disabled(list.readOnly)
            }
        } footer: {
            Text(WatchWords.trailNote)
        }
    }

    @ViewBuilder private func aircraft(_ w: Watch) -> some View {
        Section {
            if let reg = w.target.reg { LabeledContent("Registration", value: reg) }
            if w.fromRadar != nil {
                // the radar's own: this phone says only whether it is told too
                Toggle(w.target.kind == .type ? "Alert me when one is near" : "Alert me when it's near",
                       isOn: Binding(get: { w.moments.contains(.near) }, set: { turn(.near, on: $0) }))
                    .disabled(list.readOnly)
            }
            LabeledContent("Near is", value: "within \(WatchWords.miles(w.place.nm ?? WatchMatch.nearDefaultNm)) of \(w.place.kind == .me ? "you" : "your radar")")
            if let added = alerts.addedOn(w) { Text(added).foregroundColor(.secondary) }
        } footer: {
            VStack(alignment: .leading, spacing: 6) {
                if w.fromRadar != nil { Text(WatchAlertWords.addedNote) }
                if w.target.kind == .type {
                    // the radar's to tell of: the app alone looks for none
                    if !alerts.covering { Text(WatchAlertWords.typeNeeds) }
                } else if !alerts.covering { Text(WatchWords.onScreenOnly) }
                if let switchFailed { Text(switchFailed).foregroundColor(.red) }
            }
        }
        WatchClosedSection(watch: w, locked: list.readOnly, turn: { turnClosed(on: $0) })
        if w.fromRadar == nil, w.target.kind == .aircraft {
            WatchShownSection(watch: w, locked: list.readOnly, turn: { turnShown(on: $0) })
            Section {
                Button("Stop alerts for this aircraft", role: .destructive) { remove(w) }
                    .disabled(list.readOnly)
            }
        }
    }
}

// ---- which one is your flight? ---------------------------------------------------

private struct WatchPick: View {
    let id: UUID
    let done: () -> Void
    @EnvironmentObject private var list: WatchList
    @EnvironmentObject private var tracker: WatchTracker
    @State private var failed: String?

    /// The choice is saved, or it is said that it was not: the screen goes
    /// back only when it was.
    private func choose(_ hex: String?) {
        if tracker.choose(id, hex: hex) {
            done()
        } else {
            failed = list.readOnly ? WatchWords.newerFile : WatchWords.notSaved
        }
    }

    var body: some View {
        let watch = list.watches.first { $0.id == id }
        let candidates = tracker.doubts[id] ?? []
        List {
            if let watch, !candidates.isEmpty {
                ForEach(candidates, id: \.hex) { a in
                    Section {
                        VStack(alignment: .leading, spacing: 4) {
                            Text(a.flight ?? a.hex.uppercased())
                                .font(.system(.headline, design: .monospaced))
                            Text(WatchWords.whereIs(a, watch: watch) + ", " + WatchWords.altitude(a))
                                .foregroundColor(.secondary)
                            if let why = why(a, watch) {
                                Text(why).font(.callout)
                            }
                        }
                        .accessibilityElement(children: .combine)
                        Button("This one") { choose(a.hex) }.disabled(list.readOnly)
                    }
                }
                Section {
                    Button("None of these") { choose(nil) }.disabled(list.readOnly)
                } footer: {
                    VStack(alignment: .leading, spacing: 6) {
                        if list.readOnly { Text(WatchWords.newerFile) }
                        if let failed { Text(failed).foregroundColor(.red) }
                    }
                }
            } else {
                Text("Nothing to choose from now. StratoScan is still looking.").foregroundColor(.secondary)
            }
        }
        .navigationTitle(WatchWords.pickTitle)
        .navigationBarTitleDisplayMode(.inline)
    }

    private func why(_ a: WatchAircraft, _ watch: Watch) -> String? {
        guard case .doubtful(let doubt) = tracker.status[id] else { return nil }
        return WatchWords.reason(doubt, a, watch: watch, now: WatchList.now())
    }
}

// ---- add a flight, and edit one --------------------------------------------------

/// What the add and edit screen saves, worked out from plain values: no
/// screen, no list and no clock, so a test can run it.
enum WatchForm {
    /// One end of a route: an airport's code and where it is.
    struct End: Equatable {
        var code: String?
        var pos: [Double]?
    }

    /// A number or callsign as typed, without spaces or dashes, in capitals.
    static func clean(_ s: String) -> String {
        s.uppercased().filter { !$0.isWhitespace && $0 != "-" }
    }

    /// The number to read when the person finishes typing (leaves the field
    /// or presses done), or nil when it is what was last read: finishing
    /// again reads, and asks, nothing more (the #150 review, F1).
    static func settle(_ typed: String, after settled: String?) -> String? {
        let text = clean(typed)
        return text == settled ? nil : text
    }

    /// The switches that are saved: those wanted, of those offered, in the
    /// rules' own order.
    static func moments(wanted: Set<Watch.Moment>, offered: [Watch.Moment]) -> [Watch.Moment] {
        Watch.Moment.allCases.filter { wanted.contains($0) && offered.contains($0) }
    }

    /// A flight's switches, on the form and on its page alike: "is picked
    /// up by my radar" only with a radar.
    static func offered(hasRadar: Bool) -> [Watch.Moment] {
        [.tookOff, .heard, .approach, .landed].filter { $0 != .heard || hasRadar }
    }

    /// One switch turned on a flight's page: that moment on or off, the
    /// others as they were, in the rules' own order.
    static func turned(_ moments: [Watch.Moment], _ m: Watch.Moment, on: Bool) -> [Watch.Moment] {
        Watch.Moment.allCases.filter { $0 == m ? on : moments.contains($0) }
    }

    static func note(_ typed: String) -> String? {
        let text = typed.trimmingCharacters(in: .whitespaces)
        return text.isEmpty ? nil : text
    }

    /// A new flight: its target, and its route when either end is known.
    static func new(typed: String, callsign: String, day: String, dateIs: Watch.DateIs, from: End, to: End)
        -> (target: Watch.Target, matched: Watch.Matched?) {
        var matched: Watch.Matched?
        if from.code != nil || to.code != nil {
            var m = Watch.Matched(origin: from.code, destination: to.code)
            m.originPos = from.pos
            m.destinationPos = to.pos
            matched = m
        }
        return (Watch.Target(kind: .flight, number: clean(typed), date: day, callsign: callsign, dateIs: dateIs), matched)
    }

    /// A flight as edited. An airport is changed only when the person
    /// chose another: `was` is the airport the app's list has for the code
    /// saved (nil for a code it does not hold, which is then left as it
    /// was unless one is chosen).
    static func edited(_ watch: Watch, role: Watch.Role, moments: [Watch.Moment], note: String?, day: String,
                       dateIs: Watch.DateIs, wasFrom: String?, from: End?, wasTo: String?, to: End?) -> Watch {
        var w = watch
        w.role = role
        w.moments = moments
        w.note = note
        w.target.date = day
        w.target.dateIs = dateIs
        guard wasFrom != from?.code || wasTo != to?.code else { return w }
        var m = w.matched ?? Watch.Matched()
        if wasFrom != from?.code {
            m.origin = from?.code
            m.originPos = from?.pos
        }
        if wasTo != to?.code {
            m.destination = to?.code
            m.destinationPos = to?.pos
        }
        w.matched = m
        return w
    }
}

struct WatchFlightForm: View {
    @ObservedObject var viewModel: RadarViewModel
    /// The watch being edited; nil adds a flight. Editing changes the role,
    /// the switches, the note, the date and the airports, not the number.
    @ObservedObject private var alertsClosed = WatchListReporter.shared
    let editing: Watch?
    let done: () -> Void
    /// A search's result to add, filled in: its number, day and airports
    /// stay as the airline has them; the role, the switches and the note
    /// are the person's.
    var prefill: Prefill? = nil
    /// "Add without checking": what was typed in the search, and its day.
    var startTyped = ""
    var startDay: String? = nil
    /// The airports a search found it between, by code: filled in, and the
    /// part of a longer flight they are.
    var startEnds: (from: String, to: String)? = nil
    /// A flight was added (its id): the list shows it, with Undo.
    var added: ((UUID) -> Void)? = nil
    @EnvironmentObject private var list: WatchList
    @EnvironmentObject private var tracker: WatchTracker

    struct Prefill {
        var leg: FlightSearch.Leg
        var answer: FlightSearch.Answer
        var role: Watch.Role?
    }

    private enum Field { case number, callsign, note }
    @FocusState private var focus: Field?

    @State private var typed = ""
    /// What was in the field when the person last finished typing. The
    /// number is read, and its route asked for, only then: never for each
    /// character, which would send callsigns nobody meant.
    @State private var settled: String?
    @State private var callsign: String?
    /// "Which airline?": the callsigns of a code two airlines hold.
    @State private var choices: [String] = []
    @State private var problem: String?
    @State private var changing = false
    @State private var byHand = ""
    @State private var byHandProblem: String?

    @State private var day = Date()
    @State private var showCalendar = false
    @State private var dateIs = Watch.DateIs.departure
    @State private var dateIsChosen = false
    @State private var role = Watch.Role.meeting
    @State private var wanted: Set<Watch.Moment> = []
    @State private var wantedChosen = false
    @State private var note = ""
    /// Delays, gate changes and cancellations: on for "I'm on it" and
    /// "I'm meeting it" until the person chooses.
    @State private var alerts = true
    @State private var alertsChosen = false
    /// On the radar's screen (#168): on until the person makes it private.
    @State private var showOnRadar = true

    /// The airports chosen by hand.
    @State private var from: Airport?
    @State private var to: Airport?
    @State private var chooseAirports = false
    /// "Which part of the flight?": the leg's first stop.
    @State private var leg: Int?
    @State private var saveFailed: String?
    @State private var loaded = false

    static func clean(_ s: String) -> String { WatchForm.clean(s) }

    private var isSettled: Bool { settled == Self.clean(typed) }
    /// The route is asked for only with the switch on, the public network
    /// on, and for a scheduled airline's flight.
    private func mayAsk(_ cs: String) -> Bool {
        WatchTracker.routeLookupForAbsentFlights && viewModel.networkOn && !viewModel.isDemo
            && WatchFlightNumber.isScheduledAirline(callsign: cs, airlines: WatchTracker.airlines)
    }
    private var answer: WatchTracker.RouteAnswer {
        guard editing == nil, let cs = callsign, isSettled, mayAsk(cs) else { return .off }
        return tracker.routeAnswer(callsign: cs)
    }
    private var dayRange: ClosedRange<Date> {
        let cal = Calendar.current
        let today = cal.startOfDay(for: Date())
        return (cal.date(byAdding: .day, value: -1, to: today) ?? today)...(cal.date(byAdding: .year, value: 1, to: today) ?? today)
    }

    /// The switch for the airline's times is offered where there are, or
    /// may be, times: a search's result, a flight that has them, or a new
    /// flight while they can be looked up.
    private var offersAlerts: Bool {
        prefill != nil || editing?.schedule != nil || (editing == nil && viewModel.flightClient.available)
    }

    var body: some View {
        Form {
            numberSection
            if let p = prefill {
                Section {
                    LabeledContent("Date", value: (WatchWords.shortDay(FlightScreens.departureDay(p.leg)) ?? "") + ", "
                                   + WatchWords.dateIs(.departure))
                } footer: {
                    Text(WatchWords.dateIsNote(.departure))
                }
            } else {
                dateSection
            }
            Section {
                Picker("Why", selection: $role) {
                    ForEach(Watch.Role.allCases, id: \.self) { Text(WatchWords.role($0)).tag($0) }
                }
                .pickerStyle(.inline)
                .labelsHidden()
            }
            if let p = prefill {
                Section("Route") {
                    Text("From \(Self.end(p.leg.from)) to \(Self.end(p.leg.to)), from the airline's schedule.")
                }
            } else {
                routeSection
            }
            Section {
                ForEach(offered, id: \.self) { m in
                    Toggle(WatchWords.moment(m), isOn: Binding(
                        get: { wanted.contains(m) },
                        set: { on in
                            if on { wanted.insert(m) } else { wanted.remove(m) }
                            wantedChosen = true
                        }))
                }
                if offersAlerts {
                    Toggle(WatchWords.timesSwitch, isOn: Binding(get: { alerts }, set: { alerts = $0; alertsChosen = true }))
                }
            } header: {
                Text("Tell me when it")
            } footer: {
                if alertsClosed.covering { Text(WatchAlertWords.flightHeard) } else { Text(WatchWords.onScreenOnly) }
            }
            if let radar = alertsClosed.showsOn {
                Section {
                    Toggle(WatchAlertWords.showSwitch(radar.name), isOn: $showOnRadar)
                } footer: {
                    Text(WatchAlertWords.showNote)
                }
            }
            Section("Note (stays on this phone)") {
                TextField("Note", text: $note).focused($focus, equals: .note)
            }
            Section {
                Button(editing == nil ? WatchWords.addFlight : "Save") { save() }
                    .disabled(list.readOnly || (editing == nil && prefill == nil && Self.clean(typed).isEmpty))
            } footer: {
                VStack(alignment: .leading, spacing: 6) {
                    if list.readOnly { Text(WatchWords.newerFile) }
                    if let saveFailed { Text(saveFailed).foregroundColor(.red) }
                }
            }
        }
        .navigationTitle(editing == nil ? WatchWords.addFlight : "Edit")
        .navigationBarTitleDisplayMode(.inline)
        .onAppear { load() }
        // The person has finished typing when they leave the field.
        .onChange(of: focus) { was, now in if was == .number && now != .number { finished() } }
        .onChange(of: role) { _, _ in defaults() }
    }

    /// One end of a search's result: "Raleigh (RDU)".
    private static func end(_ e: FlightSearch.Leg.End) -> String {
        guard let code = e.code else { return e.city ?? e.name ?? "an airport" }
        return AirportTable.byCode(code).map(WatchWords.airport) ?? (e.city.map { "\($0) (\(code))" } ?? code)
    }

    @ViewBuilder private var dateSection: some View {
        Section {
            // A row that opens a calendar inside the form, not the compact
            // picker: its pop-up closed at once whenever the form redrew,
            // which it does as the number is read and the map updates
            // (2026-12-18).
            Button {
                focus = nil
                withAnimation { showCalendar.toggle() }
            } label: {
                LabeledContent("Date", value: day.formatted(.dateTime.weekday(.abbreviated).day().month(.abbreviated).year()))
                    .foregroundStyle(.primary)
            }
            .accessibilityHint(showCalendar ? "Closes the calendar" : "Opens a calendar to choose the day")
            if showCalendar {
                DatePicker("Date", selection: Binding(get: { day }, set: { day = $0; withAnimation { showCalendar = false } }),
                           in: dayRange, displayedComponents: .date)
                    .datePickerStyle(.graphical)
                    .labelsHidden()
            }
            Picker("The date is", selection: Binding(get: { dateIs }, set: { dateIs = $0; dateIsChosen = true })) {
                ForEach(Watch.DateIs.allCases, id: \.self) { Text(WatchWords.dateIs($0)).tag($0) }
            }
        } footer: {
            Text(WatchWords.dateIsNote(dateIs))
        }
    }

    /// "Is picked up by my radar" only with a radar.
    private var offered: [Watch.Moment] { WatchForm.offered(hasRadar: viewModel.hasRadar) }

    // ---- the number ----

    @ViewBuilder private var numberSection: some View {
        if let p = prefill {
            Section {
                LabeledContent("Flight number", value: p.leg.number ?? p.leg.callsign ?? "")
                if let cs = p.leg.callsign { LabeledContent("Air traffic control calls it", value: cs) }
            }
        } else if let w = editing {
            Section {
                LabeledContent("Flight number", value: WatchWords.name(w))
                if let cs = w.target.callsign { LabeledContent("Air traffic control calls it", value: cs) }
            }
        } else {
            Section {
                TextField("XX 123", text: $typed)
                    .textInputAutocapitalization(.characters)
                    .autocorrectionDisabled()
                    .submitLabel(.done)
                    .focused($focus, equals: .number)
                    .onSubmit { finished() }
                    .accessibilityLabel("Flight number")
                if isSettled {
                    if let problem { Text(problem).font(.callout).foregroundColor(.secondary) }
                    if !choices.isEmpty {
                        Text("Which airline?").font(.callout)
                        ForEach(choices, id: \.self) { cs in
                            Button(airline(cs)) { choices = []; use(cs) }
                        }
                    }
                    if let cs = callsign {
                        HStack {
                            Text("Air traffic control calls it \(cs).")
                            Spacer()
                            Button("Change") { byHand = cs; byHandProblem = nil; changing = true }
                                .buttonStyle(.borderless)
                        }
                        Menu("Operated by another airline? Choose it.") {
                            ForEach(partners(of: cs), id: \.self) { icao in
                                Button(airline(icao)) { use(icao + cs.dropFirst(3)) }
                            }
                        }
                        if !WatchFlightNumber.isScheduledAirline(callsign: cs, airlines: WatchTracker.airlines) {
                            Text(WatchWords.airlineOnly).font(.footnote).foregroundColor(.secondary)
                        }
                    }
                }
                if changing {
                    TextField("XXX123", text: $byHand)
                        .textInputAutocapitalization(.characters)
                        .autocorrectionDisabled()
                        .submitLabel(.done)
                        .focused($focus, equals: .callsign)
                        .onSubmit { takeByHand() }
                        .accessibilityLabel("What air traffic control calls it")
                    if let byHandProblem { Text(byHandProblem).font(.callout).foregroundColor(.secondary) }
                    Button("Use this callsign") { takeByHand() }
                }
            } header: {
                Text("Flight number")
            }
        }
    }

    /// The airline a callsign's three letters belong to, by the name the
    /// app's table gives it.
    private func airline(_ callsign: String) -> String {
        let icao = String(callsign.prefix(3))
        return AirlineTable.byICAO[icao]?.name ?? icao
    }

    /// The scheduled airlines another could be flying for. The app holds no
    /// list of which airline flies for which, so every other one is
    /// offered, by name.
    private func partners(of callsign: String) -> [String] {
        WatchTracker.airlines.filter { $0 != callsign.prefix(3) }.sorted { airline($0) < airline($1) }
    }

    /// The person has finished typing: read the number once, and ask its
    /// route once.
    private func finished() {
        guard let text = WatchForm.settle(typed, after: settled) else { return }
        settled = text
        callsign = nil; choices = []; problem = nil; changing = false; leg = nil
        guard !text.isEmpty else { return }
        switch WatchFlightNumber.parse(text, iataToIcao: WatchTracker.iataToIcao) {
        case .callsign(let cs): use(cs)
        case .airline(_, _, let callsigns):
            if callsigns.count == 1 { use(callsigns[0]) } else { choices = callsigns }
        case .unknownAirline: problem = WatchWords.unknownAirline
        case .invalid: problem = WatchWords.notANumber
        }
    }

    /// One callsign is settled on: only now, and only this one, is asked.
    private func use(_ cs: String) {
        callsign = cs
        leg = nil
        chooseAirports = false
        if mayAsk(cs) { tracker.askRoute(callsign: cs) }
    }

    private func takeByHand() {
        guard case .callsign(let cs) = WatchFlightNumber.parse(Self.clean(byHand), iataToIcao: [:]) else {
            byHandProblem = WatchWords.notACallsign
            return
        }
        changing = false
        byHandProblem = nil
        problem = nil
        choices = []
        use(cs)
    }

    // ---- the route ----

    @ViewBuilder private var routeSection: some View {
        switch answer {
        case .stops(let stops) where stops.count >= 2 && !chooseAirports:
            Section {
                if stops.count > 2 {
                    Picker("Which part of the flight?", selection: Binding(get: { part(of: stops) }, set: { leg = $0 })) {
                        Text("Choose").tag(Int?.none)
                        ForEach(0..<(stops.count - 1), id: \.self) { i in
                            Text("\(Self.stop(stops[i])) to \(Self.stop(stops[i + 1]))").tag(Int?.some(i))
                        }
                    }
                    .pickerStyle(.inline)
                } else {
                    Text("From \(Self.stop(stops[0])) to \(Self.stop(stops[1])), from route records, which can be out of date.")
                }
                Button("Not right? Choose airports") { chooseAirports = true }
            } header: {
                Text("Route")
            } footer: {
                if stops.count > 2 { Text("From route records, which can be out of date.") }
            }
        case .asking where !chooseAirports:
            Section("Route") {
                HStack { ProgressView(); Text("Asking for the route").foregroundColor(.secondary) }
                Button("Choose airports") { chooseAirports = true }
            }
        default:
            Section {
                NavigationLink {
                    WatchAirportPicker(title: "From") { from = $0 }
                } label: {
                    LabeledContent("From", value: from.map(WatchWords.airport) ?? "Not chosen")
                }
                NavigationLink {
                    WatchAirportPicker(title: "To") { to = $0 }
                } label: {
                    LabeledContent("To", value: to.map(WatchWords.airport) ?? "Not chosen")
                }
            } header: {
                Text("Route")
            } footer: {
                routeNote
            }
        }
    }

    @ViewBuilder private var routeNote: some View {
        switch answer {
        case .noRoute: Text(WatchWords.routeNotFound(callsign ?? ""))
        case .noAnswer: Text(WatchWords.routeNoAnswer)
        default:
            if from == nil && to == nil { Text(WatchWords.noRoute + ". You can save without them.") }
        }
    }

    private static func stop(_ s: FeedRouteStop) -> String {
        if let code = s.code, !code.isEmpty { return AirportTable.byCode(code).map(WatchWords.airport) ?? code }
        return s.city ?? s.name ?? "an airport"
    }

    /// The part chosen, or the one between the airports it was searched by.
    private func part(of stops: [FeedRouteStop]) -> Int? {
        if let leg { return leg }
        guard let e = startEnds, stops.count > 2 else { return nil }
        return (0..<(stops.count - 1)).first { stops[$0].code == e.from && stops[$0 + 1].code == e.to }
    }

    /// The route as it will be saved: codes, and where they are.
    private func ends() -> (origin: String?, originPos: [Double]?, destination: String?, destinationPos: [Double]?) {
        if case .stops(let stops) = answer, stops.count >= 2, !chooseAirports {
            guard let i = stops.count == 2 ? 0 : part(of: stops), i + 1 < stops.count else { return (nil, nil, nil, nil) }
            func pos(_ s: FeedRouteStop) -> [Double]? {
                if let lat = s.lat, let lon = s.lon { return [lat, lon] }
                return s.code.flatMap { AirportTable.byCode($0) }.map { [$0.coordinate.lat, $0.coordinate.lon] }
            }
            return (stops[i].code, pos(stops[i]), stops[i + 1].code, pos(stops[i + 1]))
        }
        func pos(_ a: Airport?) -> [Double]? { a.map { [$0.coordinate.lat, $0.coordinate.lon] } }
        return (from?.code, pos(from), to?.code, pos(to))
    }

    // ---- defaults, loading and saving ----

    /// By the role, until the person has chosen for themselves: the date is
    /// the arrival day for someone meeting the flight; the switches are the
    /// rules' own.
    private func defaults() {
        if !dateIsChosen { dateIs = role == .meeting ? .arrival : .departure }
        if !wantedChosen {
            wanted = Set(WatchRules.defaultMoments(target: Watch.Target(kind: .flight), role: role))
        }
        if !alertsChosen { alerts = role != .following }
    }

    private func load() {
        guard !loaded else { return }
        loaded = true
        if let p = prefill {
            role = p.role ?? .meeting
            dateIs = .departure
            dateIsChosen = true
            day = WatchWords.day(FlightScreens.departureDay(p.leg)) ?? Date()
            defaults()
            return
        }
        guard let w = editing else {
            defaults()
            if let d = WatchWords.day(startDay) { day = d }
            if let e = startEnds { from = AirportTable.byCode(e.from); to = AirportTable.byCode(e.to) }
            if !startTyped.isEmpty { typed = startTyped; finished() } else { focus = .number }
            return
        }
        dateIsChosen = true
        wantedChosen = true
        alertsChosen = w.scheduleAlerts != nil
        role = w.role ?? .following
        alerts = w.scheduleAlerts ?? (role != .following)
        dateIs = w.target.dateIs ?? .departure
        day = WatchWords.day(w.target.date) ?? Date()
        wanted = Set(w.moments)
        note = w.note ?? ""
        showOnRadar = w.showOnRadar
        from = w.matched?.origin.flatMap { AirportTable.byCode($0) }
        to = w.matched?.destination.flatMap { AirportTable.byCode($0) }
    }

    /// Why the flight was not saved, said beside the button (the number is
    /// at the top of a long form, out of sight from there) and read out.
    private func refuse(_ why: String) {
        saveFailed = why
        AccessibilityNotification.Announcement(why).post()
    }

    private func save() {
        saveFailed = nil
        if prefill != nil { savePrefilled(); return }
        let moments = WatchForm.moments(wanted: wanted, offered: offered)
        if let old = editing {
            // Airports are changed only when the person chose others: codes
            // the app's list does not hold are left as they were.
            func end(_ a: Airport?) -> WatchForm.End? { a.map { .init(code: $0.code, pos: [$0.coordinate.lat, $0.coordinate.lon]) } }
            var w = WatchForm.edited(old, role: role, moments: moments, note: WatchForm.note(note), day: WatchWords.dayString(day),
                                     dateIs: dateIs,
                                     wasFrom: old.matched?.origin.flatMap { AirportTable.byCode($0) }?.code, from: end(from),
                                     wasTo: old.matched?.destination.flatMap { AirportTable.byCode($0) }?.code, to: end(to))
            if alertsChosen { w.scheduleAlerts = alerts }
            w.showOnRadar = showOnRadar
            // Nothing is shown as saved that was not.
            if tracker.edited(w) { done() } else { refuse(list.readOnly ? WatchWords.newerFile : WatchWords.notSaved) }
            return
        }
        finished()
        // A callsign typed after "Change" and not yet taken is taken now:
        // it is what the person last said the flight is called.
        if changing {
            takeByHand()
            if changing { refuse(byHandProblem ?? WatchWords.notACallsign); return }
        }
        guard let cs = callsign else {
            if problem == nil && choices.isEmpty { problem = WatchWords.notANumber }
            refuse(problem ?? WatchWords.chooseAirline)
            return
        }
        let route = ends()
        let made = WatchForm.new(typed: typed, callsign: cs, day: WatchWords.dayString(day), dateIs: dateIs,
                                 from: .init(code: route.origin, pos: route.originPos),
                                 to: .init(code: route.destination, pos: route.destinationPos))
        // No aircraft is known yet, so there is nothing to refuse: the
        // rules refuse a hidden or private one when it is matched.
        switch list.add(target: made.target, role: role, place: Watch.Place(kind: .open), moments: moments,
                        note: WatchForm.note(note), dbFlags: nil, rarePrivate: nil, category: nil,
                        matched: made.matched, showOnRadar: showOnRadar, groups: NotableGroups.shared) {
        case .added(let w):
            // "Not right? Choose airports", and none chosen: the route is not put back later
            if chooseAirports, route.origin == nil, route.destination == nil { tracker.routeTurnedDown(w.id) }
            if alertsChosen, offersAlerts {
                var x = w
                x.scheduleAlerts = alerts
                tracker.edited(x)
            }
            added?(w.id)
            done()
        case .refused: refuse(WatchWords.cantBeWatched)
        case .failed: refuse(list.readOnly ? WatchWords.newerFile : WatchWords.notSaved)
        }
    }
}

extension WatchFlightForm {
    /// A search's result, added with the role, switches and note chosen
    /// here: the tracker adds it with the airline's schedule, then the
    /// person's choices are saved on it.
    fileprivate func savePrefilled() {
        guard let p = prefill else { return }
        let moments = WatchForm.moments(wanted: wanted, offered: offered)
        switch tracker.searched(p.leg, answer: p.answer, role: role, also: nil, showOnRadar: showOnRadar) {
        case .added(var w):
            w.moments = moments
            w.note = WatchForm.note(note)
            w.scheduleAlerts = alertsChosen ? alerts : nil
            if tracker.edited(w) {
                added?(w.id)
                done()
            } else {
                refuse(list.readOnly ? WatchWords.newerFile : WatchWords.notSaved)
            }
        case .refused: refuse(WatchWords.cantBeWatched)
        case .failed: refuse(list.readOnly ? WatchWords.newerFile : WatchWords.notSaved)
        }
    }
}

/// An airport for a flight's route, from the app's own list: searched on
/// the phone, so what is typed goes nowhere.
struct WatchAirportPicker: View {
    let title: String
    var offersNone = true
    let pick: (Airport?) -> Void
    @Environment(\.dismiss) private var dismiss
    @State private var query = ""
    @State private var found: [Airport] = []

    private var asked: String { query.trimmingCharacters(in: .whitespaces) }

    var body: some View {
        List {
            if offersNone { Button("None") { pick(nil); dismiss() } }
            ForEach(found) { a in
                Button { pick(a); dismiss() } label: {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(WatchWords.airport(a)).foregroundColor(.primary)
                        Text(a.name).font(.footnote).foregroundColor(.secondary)
                    }
                }
            }
        }
        .searchable(text: $query, placement: .navigationBarDrawer(displayMode: .always),
                    prompt: "Airport code, name or city")
        .autocorrectionDisabled()
        .navigationTitle(title)
        .navigationBarTitleDisplayMode(.inline)
        .task(id: asked) {
            let text = asked
            let list = await Task.detached(priority: .userInitiated) { AirportTable.search(text) }.value
            guard !Task.isCancelled else { return }
            found = list
        }
    }
}

// ---- in an aircraft's details ----------------------------------------------------

/// A button that says what it does in a short line under its name, as the
/// radar's own screen has it (index.html, dpAct).
struct LineButton: View {
    let title: String
    let line: String
    let action: () -> Void
    init(_ title: String, line: String, action: @escaping () -> Void) { self.title = title; self.line = line; self.action = action }

    var body: some View {
        Button(action: action) {
            VStack(alignment: .leading, spacing: 2) {
                Text(title).font(.body.weight(.semibold))
                Text(line).font(.footnote).foregroundColor(.secondary)
            }
            .multilineTextAlignment(.leading)
            .fixedSize(horizontal: false, vertical: true)
            .frame(maxWidth: .infinity, minHeight: 44, alignment: .leading)
        }
        .buttonStyle(.bordered)
        .accessibilityElement(children: .ignore)
        .accessibilityAddTraits(.isButton)
        .accessibilityLabel(title)
        .accessibilityHint(line)
        .accessibilityAction { action() }
    }
}

/// The watch buttons of an aircraft's details (#163, #179): "Track this
/// flight" and "Alert me when it's near". A hidden aircraft is offered neither.
struct WatchDetailActions: View {
    @ObservedObject var viewModel: RadarViewModel
    let plane: PlaneState
    @Environment(\.watchTracker) private var tracker
    @Environment(\.watchList) private var list
    @ObservedObject private var alerts = WatchListReporter.shared
    /// What the last tap came to, said under the buttons.
    @State private var said: String?

    /// The flight watch that already has this aircraft.
    private var mine: Watch? {
        list?.watches.first { $0.target.kind == .flight && $0.matched?.hex == plane.hex && !WatchWords.ended($0) }
    }

    var body: some View {
        if let tracker, !viewModel.isHidden(plane.hex) {
            VStack(alignment: .leading, spacing: 8) {
                Group {
                    if let mine {
                        Label("In \(WatchWords.listTitle) as \(WatchWords.name(mine))", systemImage: "airplane")
                            .font(.callout).foregroundColor(.secondary)
                    } else if tracker.canBeMyFlight(plane) {
                        // an airline's callsign, on an aircraft that is not hidden
                        LineButton("Track this flight", line: alerts.trackLine(hasRoute: tracker.knowsWhereTo(plane))) { say(tracker.myFlight(plane), added: "Added to \(WatchWords.listTitle).") }
                    }
                    if WatchTracker.tailWatches {
                        switch tracker.tailOffer(plane) {
                        case .watch where plane.fromFeed:
                            // only a record the radar itself has identified
                            LineButton("Alert me when it's near", line: "This aircraft, on any flight, until you remove it") {
                                say(tracker.keepAnEye(on: plane), added: alerts.covering ? WatchAlertWords.nearAdded : FlightScreens.watchNear)
                            }
                        case .stop(let id):
                            let nm = list?.watches.first { $0.id == id }?.place.nm ?? WatchMatch.nearDefaultNm
                            LineButton("Stop alerts for this aircraft", line: "On, within \(Int(nm.rounded())) nm") {
                                said = tracker.stopAlerts(id) ? nil : list?.readOnly == true ? WatchWords.newerFile : WatchWords.notSaved
                            }
                        default: EmptyView()
                        }
                    }
                }
                if WatchTracker.tailWatches {
                    switch tracker.tailOffer(plane) {
                    case .notIdentified:
                        Text(WatchWords.notIdentified).font(.footnote).foregroundColor(.secondary)
                    case .refused:
                        Text(WatchWords.cantBeWatched).font(.footnote).foregroundColor(.secondary)
                    default: EmptyView()
                    }
                }
                if let said { Text(said).font(.footnote).foregroundColor(.secondary) }
            }
        }
    }

    private func say(_ result: WatchList.AddResult, added: String) {
        switch result {
        case .added: said = added
        case .refused: said = WatchWords.cantBeWatched
        case .failed: said = list?.readOnly == true ? WatchWords.newerFile : WatchWords.notSaved
        }
    }
}
