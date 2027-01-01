# Watch rules

A watch is something a person asked the app to look out for: a flight, one
aircraft, a type, or a notable group. This page is the one statement of the
rules that decide what a watch matches, where the aircraft is thought to be,
and which moments it has reached (#154). Each engine that runs them (Swift
in the app, Python for the radar) is checked against the same fixture,
`tests/fixtures/watch-rules.json`, so the copies cannot drift. The radar's
screen does not run the rules; it draws what the radar works out.

Everything is pinned by the fixture.

Every number has a name, the same in each engine. Distances are great-circle
distances in nautical miles on a sphere of radius `EARTH_NM`. Times are whole
Unix seconds. `round(x)` is `floor(x + 0.5)`.

| Name | Value | For |
|---|---|---|
| `HIDDEN_MASK` | 12 | 4 is PIA, 8 is LADD |
| `FLIGHT_LANDED_KEEP_S` | 3,600 | expiry: one hour |
| `FLIGHT_CANCELLED_KEEP_S` | 86,400 | expiry: one day |
| `FLIGHT_LOST_KEEP_S` | 172,800 | expiry: two days |
| `FLIGHT_UNMATCHED_KEEP_S` | 302,400 | expiry: three and a half days |
| `EARTH_NM` | 3,440.065 | every distance |
| `MATCH_BEFORE_S` | 43,200 | matching, only when the origin is unknown |
| `MATCH_AFTER_S` | 129,600 | the same |
| `MATCH_ORIGIN_NM` | 50 | matching |
| `MATCH_ROUTE_NM` | 100 | matching |
| `MATCH_HEADING_DEG` | 90 | matching |
| `MATCH_STALE_S` | 180 | a position older than this is not matched on |
| `MATCH_CLIMB_FPM` | 300 | airborne near the origin and climbing is a clean departure |
| `DEPART_SLACK_S` | 10,800 | how far outside its day a flight may lie: longitude time and clock time differ |
| `DEPART_LATE_S` | 21,600 | a delayed flight may leave this long after its day ends |
| `EDGE_INSIDE_S` | 3,600 | the first and last hour of the day are asked about |
| `GROUND_EARLY_S` | 7,200 | an aircraft waiting on the ground may be this much earlier |
| `MATCH_CRUISE_KT` | 450 | the speed assumed where none was heard |
| `ESTIMATE_AFTER_S` | 60 | silence before a position is an estimate |
| `ESTIMATE_BEND_S` | 120 | how long an estimate keeps its heard track before bending to the destination |
| `ESTIMATE_MIN_GS_KT` | 40 | below this no estimate moves and no time is given |
| `ESTIMATE_NO_DEST_MAX_S` | 7,200 | how long an estimate with no destination is carried |
| `LOST_AFTER_S` | 1,800 | counted from when the estimate reaches the destination |
| `TURNED_AWAY_DEG` | 90 | turned away |
| `TURNED_AWAY_S` | 300 | turned away |
| `TURNED_AWAY_OUTSIDE_NM` | 30 | turns nearer the destination than this are the pattern |
| `ETA_SLOW_NM` | 40 | the time to arrival: the last stretch is flown slower |
| `ETA_SLOW_KT` | 210 | the same |
| `ETA_FINAL_NM` | 10 | and the end of it slower still |
| `ETA_FINAL_KT` | 150 | the same |
| `NEAR_DEFAULT_NM` | 10 | near |
| `NEAR_REARM_S` | 3,600 | an aircraft watch's visit ends after this long away or unheard |
| `NEAR_ALERT_KEEP_S` | 86,400 | how long a visit an alert has told of may go on without being told again |
| `TOOK_OFF_NM` | 10 | took off, seen |
| `TOOK_OFF_LATE_S` | 1,800 | an estimated take-off older than this is recorded, not told |
| `APPROACH_NM` | 50 | approach |
| `APPROACH_DESCENT_FPM` | -300 | descending |
| `LANDED_NM` | 5 | landed |
| `LANDED_SEEN_S` | 300 | a landing was seen only if the aircraft was heard this recently before it |
| `PROBABLY_LANDED_NM` | 10 | probably landed |
| `PROBABLY_LANDED_GS_KT` | 200 | probably landed |
| `PROBABLY_LANDED_AFTER_S` | 300 | probably landed, last heard low |
| `PROBABLY_LANDED_ALT_FT` | 2,000 | at or below this it was low |
| `PROBABLY_LANDED_HIGH_AFTER_S` | 900 | probably landed, last heard higher |
| `SEARCH_STEP_NM` | 250 | where to look |
| `SEARCH_ROUTE_MAX` | 10 | where to look |
| `SEARCH_LOST_NM` | 150 | where to look |
| `SEARCH_AFTER_S` | 64,800 | the longest flight looked for |
| `SEARCH_GROUND_AFTER_S` | 900 | a flight last heard on the ground longer ago than this is also looked for along its route |
| `TRAIL_MIN_S` | 45 | a flight's trail |
| `TRAIL_GAP_S` | 180 | a flight's trail |
| `TRAIL_MAX_POINTS` | 2,000 | a flight's trail |
| `TOL_NM` | 0.1 | comparison only |
| `TOL_S` | 1 | comparison only |

The `BUDGET_...` numbers are in section 11.

Limits, stated once:

- **Longitude stands in for the time zone.** The app has no time zones, so a
  flight's day starts at 00:00 UTC of its date less four minutes for every
  degree of longitude east. That is up to about three hours from clock time
  in a few places. `DEPART_SLACK_S` covers it, and a flight in the first or
  last hour of its day is always asked about, never matched silently.
- **A private category can only be told from a radar's own record.** The
  network's records carry no category. So an aircraft watch matches only a
  record that carries a radar's labels, and a flight watch on an airline
  callsign seen only on the network is matched without that check.
- **The sweep along a route is a best effort.** Ten points at most, so a
  route longer than about 3,000 nm is looked at with gaps in the middle. The
  dependable find is at the origin.

## 1. Inputs

The rules are pure: everything they use is passed in, the time included.

- **A watch**, as the app's file holds it (below).
- **Aircraft**, each a record. Either one of the radar's core feed
  (`/api/aircraft`): `hex`, `source` (`antenna` or `network`), `flight`,
  `reg`, `lat`, `lon`, `alt`, `gs`, `track`, `vrate`, `seenPos`, `dbFlags`,
  `type`, `rare`, `notable`. Or one of the public network's, as the relay
  gives it: `hex`, `flight`, `r`, `t`, `lat`, `lon`, `alt_baro`, `gs`,
  `track`, `baro_rate`, `seen_pos`, `dbFlags`, and in the fixture `source`
  `network`; it has no `rare` and no `notable`. A record from an older radar
  has no `dbFlags`, and its `rare` has no `group` or `private`.
- **Places**: the radar's position and the phone's, each `[lat, lon]` or
  nothing. A flight's airports are in the watch (`matched.originPos`,
  `matched.destinationPos`).
- **`now`**, in whole Unix seconds. All times are whole Unix seconds.
- **The shared group table**, `shared/notable-groups.json`.

### The record

```json
{"id": "00000000-0000-4000-8000-000000000001",
 "created": 1767884400,
 "target": {"kind": "flight", "number": "XX123", "date": "2026-01-10", "callsign": "XXX123"},
 "role": "meeting",
 "place": {"kind": "saved", "name": "RDU airport", "lat": 35.8776, "lon": -78.7875},
 "moments": ["approach", "landed"],
 "showOnRadar": true,
 "secret": "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=", "note": "notsecret placeholder note",
 "matched": {"hex": "a00001", "reg": "N12345", "callsign": "XXX123",
             "origin": "QQA", "destination": "RDU", "state": "approach",
             "firstMatchedAt": 1768068000, "lastSeenAt": 1768075200}}
```

| Key | Holds |
|---|---|
| `id` | a UUID |
| `created` | when it was added |
| `target.kind` | `flight`, `aircraft`, `type` or `group` |
| `target.number`, `target.date`, `target.callsign` | a flight: its number as typed (upper case, no spaces), its date as `YYYY-MM-DD` with no time zone, its callsign |
| `target.dateIs` | a flight: `departure` (the day it leaves; also when the key is missing) or `arrival` (the day it arrives) |
| `target.hex`, `target.reg`, `target.callsign` | an aircraft: its address (six lower-case hex digits), registration or callsign |
| `target.typeCode` | a type: the ICAO designator |
| `target.group` | a group: its id in the shared table |
| `role` | flights only: `on_it`, `meeting` or `following` |
| `place.kind` | `radar` (with `unit`), `me`, `saved` (with `name`, `lat`, `lon`) or `open` (only while the app is open) |
| `place.nm` | how near counts as near; `NEAR_DEFAULT_NM` when missing |
| `moments` | any of `took_off`, `heard`, `near`, `approach`, `landed`; kept in that order, none twice |
| `showOnRadar` | whether the radar's screen may show it (#168). True for every flight and aircraft until the person makes it private; always false for a group, and for what was added at the radar itself |
| `secret` | 32 random bytes in base64, made on the phone, for the once-only key of section 6 |
| `note` | the person's own words; never leaves the phone |
| `matched` | what the rules have filled in (below) |
| `schedule` | a flight: the airline's schedule, from the relay's flight lookup, when the phone has one (section 14). Only `status`, `from.sched`, `from.revised`, `to.sched` and `to.revised` are read by the rules |
| `scheduleAlerts`, `lookup` | the phone's own: never read by the rules |
| `fromSearch` | an aircraft made by "Alert me when" after a search that did not see it (#219; missing means no), or typed at the radar's screen and not known to the radar yet. The phone's own: never read by the rules. On the phone a hidden or private aircraft is never seen for it, and the watch is never removed for that (docs/flight-lookups.md) |
| `alertsClosed` | tell of it with the app closed too, once that is on in Settings (#159; missing means yes). The phone's own: never read by the rules, and never sent; a watch switched off asks the radar for no moment, and is left out of its list unless its screen shows it (section 15) |

`matched`, every key optional:

| Key | Holds |
|---|---|
| `hex`, `reg`, `callsign` | the aircraft flying the flight, once known; the callsign in normal form (section 3) |
| `origin`, `destination` | the airports' codes |
| `originPos`, `destinationPos` | each `[lat, lon]` |
| `routeUnconfirmed` | true: the route does not fit where the aircraft is, and no path is drawn |
| `confirmed` | true: the person chose this aircraft |
| `rejected` | addresses the person said are not the flight |
| `state` | section 4 |
| `firstMatchedAt`, `lastSeenAt`, `landedAt` | times |
| `last` | the last position heard: `lat`, `lon`, `altFt` (barometric; missing on the ground or when unknown), `ground`, `gs`, `track`, `vrate`, `callsign` (normal form), `at`, `antenna`. Flight watches only |
| `airborneAt` | when the first airborne position was heard |
| `awaySince` | when it was first heard heading away from the destination (section 5) |
| `elsewhere` | true: on the ground somewhere that is not the destination, after flying |
| `over` | true: the aircraft was next heard on a later flight; final |
| `nearAt`, `visit` | aircraft watches: when it was last heard inside the distance, and which visit that was |
| `fired` | the moments reached: each `moment`, `at`, and where they apply `certain` (landed: false is "probably landed"), `timeEstimated` (true: the time was worked out, not seen), `etaS` (approach), `visit` (near, on an aircraft watch) |

A flight watch with a route and no aircraft yet has `matched` with the
airports and no `hex`. An aircraft watch keeps `nearAt`, `visit` and its last
`fired` entry, never a position. A file written before these keys reads the
same; the file's `v` stays 1.

A key that holds nothing is left out; a reader takes a missing key and a
`null` as the same. `matched.state` is one of `waiting`, `airborne`,
`estimated`, `approach`, `landed`, `probably_landed`, `lost`.

The file is `{"v": 1, "watches": [...]}`. Saving a watch sends nothing
anywhere.

## 2. Refusals

Some aircraft are never watched. Given a target and the aircraft it is about
(or none, when no aircraft is known yet), the first of these that applies is
the answer:

1. **`hidden`**: the aircraft's `dbFlags & HIDDEN_MASK` is not 0. Its
   operator asked the FAA to limit its tracking data (LADD) or flies under a
   privacy address (PIA). A hidden aircraft is never watched, followed,
   matched or alerted on. A record with no `dbFlags` (an older radar) is not
   hidden by this rule.
2. **`private_category`**: the aircraft's `rare.private` is true, or its
   `notable.category` is in the shared table's `private` list. The second
   half is what refuses an aircraft on an older radar, whose records carry no
   `private` mark; it also holds when a radar's mark and the app's list
   disagree.
3. **`unknown_group`**: the target's kind is `group` and its `group` is not
   the id of a group in the shared table (a missing id included). Only group
   targets are checked.

Otherwise the watch is allowed. In particular these are **not** refusals:

- a government or state aircraft (a VC-25 included) watched by tail: the
  government group is off until a person turns it on, and naming one airframe
  is that person's own choice;
- a watch on the government group itself;
- an aircraft in an ungrouped category, or in a category the table has never
  heard of;
- an aircraft whose flags are 1 (military) or 2 (interesting) only.

The same check runs when a watch is added and each time a watch would match
an aircraft, so an aircraft that becomes hidden stops matching.

## 3. Matching

### An aircraft, from a record

| Value | From |
|---|---|
| address | `hex`, in lower case, spaces removed |
| `flight` | `flight` with the spaces at its ends trimmed; nothing when empty |
| `reg`, type | `reg` and `type.code`; `r` and `t` of a network record |
| position | `lat`, `lon` |
| `ground`, `altFt` | `alt` (or `alt_baro`): the text `ground` is on the ground; a number is barometric feet |
| `gs`, `track` | the same keys |
| `vrate` | `vrate`, else `baro_rate`, else `geom_rate` |
| `at` | `now - round(seenPos)` (or `seen_pos`); `now` when the record gives no age |
| `antenna` | `source` is missing or `antenna` |
| `labelled` | `source` is not `network`: the record carries a radar's own labels |
| refused | section 2, from `dbFlags`, `rare.private` and `notable.category` |

### Letters, digits and spaces

Everywhere in these rules a letter is one of `A` to `Z`, a digit one of `0`
to `9`, and a space one of four characters: the space, the tab, the line
feed and the carriage return. Text is read one Unicode character (scalar) at
a time. A digit of another script, any other kind of space, and a mark
joined to a letter are none of these: they stay in the text as they are, so
the text is then "any other text" below, or not a flight number at all
(section 12). Two texts are the same when they are the same character for
character. Aircraft send none of this; it is said so that every engine
reads a stray character the same way.

### Callsigns

Callsigns are compared in **normal form**: upper case, spaces removed, and
when the text is three letters followed by a digit, the leading zeros of what
follows the letters dropped (`XXX0123` is `XXX123`; all zeros is `XXX0`).
A digit always stays before a letter: where dropping the zeros would leave
a letter first, one zero is kept (`XXX00A` is `XXX0A`).
Letters after the digits are kept and compared whole (`XXX12AB` is not
`XXX12A`). Any other text is compared as it stands.

### A flight

A flight watch with no aircraft yet (`matched.hex` missing). O and D are
`matched.originPos` and `matched.destinationPos`, `L` the distance between
them. **With no destination known there are no candidates: never the callsign
alone.** A watch whose date is missing or is not a real day has none either.

The watch's day starts at `T0 = dayStart(date) - round(X.lon * 240)`, where X
is O for a departure date and D for an arrival date.

An aircraft is a **candidate** when all of these hold:

1. It is not refused (section 2).
2. Its callsign equals the watch's `target.callsign`, in normal form.
3. Its address is not in `matched.rejected`.
4. It has a position, and `now - at <= MATCH_STALE_S`.
5. It is placed like the flight, by exactly one of:
   - (a) on the ground within `MATCH_ORIGIN_NM` of O;
   - (b) airborne within `MATCH_ORIGIN_NM` of O and not descending (`vrate`
     missing, or above `APPROACH_DESCENT_FPM`). An aircraft descending into
     O is arriving there on an earlier flight, and is no candidate;
   - (c) airborne farther than `MATCH_ORIGIN_NM` from O, within
     `MATCH_ROUTE_NM` of the great-circle segment from O to D (of the nearer
     end when it is beyond either), with a track within `MATCH_HEADING_DEG`
     of the bearing from it to D. With no track it is no candidate.
6. It is the flight of that day. Its time `t` is:
   - for a departure date, when it left: `now` for (a) and (b);
     `at - round(distance(O, aircraft) / MATCH_CRUISE_KT * 3600)` for (c);
   - for an arrival date, when it will arrive:
     `now + round(L / MATCH_CRUISE_KT * 3600)` for (a); `at + eta` for (b)
     and (c), with `eta` as section 5 at its own speed, or at
     `MATCH_CRUISE_KT` when it has none or is slower than
     `ESTIMATE_MIN_GS_KT`.

   `t` must lie from `T0 - DEPART_SLACK_S` to
   `T0 + 86,400 + DEPART_LATE_S`, both included. For (a) with a departure
   date the start is `GROUND_EARLY_S` earlier still.

**With only D known** (no O): a candidate passes 1 to 4, is airborne with a
track within `MATCH_HEADING_DEG` of the bearing to D, and `now` lies from
`dayStart - MATCH_BEFORE_S` to `dayStart + MATCH_AFTER_S`.

The result, the first that applies:

| Result | When | What happens |
|---|---|---|
| none | no candidate | keep looking |
| doubtful, `several` | two or more candidates | the person is asked to pick; the addresses are given in the order the aircraft came |
| doubtful, `no_origin` | one candidate, O unknown | asked |
| doubtful, `edge` | one candidate whose `t` is before `T0 + EDGE_INSIDE_S` or after `T0 + 86,400 - EDGE_INSIDE_S` | asked: it may be the flight of the day before or after |
| doubtful, `unclear` | one candidate by (b) that is not climbing (`vrate` missing or below `MATCH_CLIMB_FPM`) | asked: a level aircraft near the origin may be arriving |
| match | one candidate and no doubt | `matched.hex`, `reg`, `callsign` (normal form) and `firstMatchedAt` (`now`) are set, and the same frame goes on to section 4 with that aircraft |

A doubtful result sets nothing. A person's choice is not an input of the
rules: whoever runs them sets `matched.hex` and `confirmed`, or adds the
address to `rejected`.

Once `matched.hex` is set, only that address is followed, whatever callsign
it shows next, until the watch ends or the flight is over (section 4). One
thing undoes a match short of that: an aircraft that has not yet flown as
the flight and is next heard in the air as another (section 4).

**A matched aircraft that is refused later** (it turns out hidden or
private): `matched` goes back to `origin`, `destination`, `originPos`,
`destinationPos`, `routeUnconfirmed` and `rejected` only. Everything else is
cleared, and the address is **not** added to `rejected`: rule 1 refuses it
again in every later frame, and the file keeps no trace of it. Nothing is
raised, and the frame ends there. Whoever runs the rules deletes its trail.
This is done before anything else in the frame, and to a watch that has
landed or is over as well.

**A refused aircraft leaves `rejected` too.** In every frame, the address of
any refused aircraft in that frame is taken out of `matched.rejected` (an
empty list is removed).

**The same number flown again the same day** is told apart by rules 5 and 6:
the earlier flight is heading the wrong way or descending into the origin;
the return flight is heading away from the destination; the day before's
flight is outside the day. Near the ends of the day the rules cannot know,
and the person is asked. A flight delayed more than `DEPART_LATE_S` past its
day is not matched.

### An aircraft

An aircraft watch (`target.hex`) is matched by the record with that address
that is `labelled`. A network record is never matched to an aircraft watch.
If that record is refused, the frame says `remove`, and whoever runs the
rules removes the watch. (The rules read nothing from a network record for
an aircraft watch. Whoever runs them may still remove the watch on a network
record's word that the aircraft is hidden; the app does.) Watches by registration, callsign, type and group
match nothing yet.

## 4. States

| State | Means |
|---|---|
| `waiting` | no aircraft yet, or its aircraft is on the ground and has not flown |
| `airborne` | heard in the air |
| `estimated` | silent for longer than `ESTIMATE_AFTER_S`; its place is worked out (section 5) |
| `approach` | within `APPROACH_NM` of the destination and descending |
| `landed` | seen on the ground at the destination. Final |
| `probably_landed` | lost low and slow near the destination, or over |
| `lost` | silent for long after it should have arrived |

A watch with no `matched.state` is `waiting`. A watch that is `landed`, or
`over`, is never changed again and never matches again, with two
exceptions, both section 3's and both about aircraft that may not be
watched: a refused address leaves `rejected`, and a watch whose own aircraft
turns out refused goes back to its route alone, landed or not, so the file
keeps no trace of that aircraft.

**One record for an address.** A frame may hold several records for one
address (addresses are read in lower case). The rules read one of them: for
a flight watch the one with the newest position, for an aircraft watch the
labelled one with the newest position. A record with no position counts as
older than any with one, and of two equally new the first is read. That
record is refused (section 2) when any of the records it was chosen from is
refused. Aircraft keep the order their addresses first came in.

Each frame, for a flight watch with `matched.hex`: R is the record with that
address in this frame, if it has a position newer than `matched.last.at` (or
there is no `last`). However old that position is: `MATCH_STALE_S` is for
finding a flight, not for following one. `prev` is `matched.last` before this frame, and
`gap = R.at - prev.at`. `eta(prev)` is section 5's, from `prev` to D at
`prev.gs`; nothing when `prev` was on the ground.

### Heard (R exists)

**Flying as another flight**, first of all. When `airborneAt` is empty (the
aircraft has not been heard in the air as this flight), R is in the air,
and R shows a callsign other than `matched.callsign` (both in normal form,
both present): it is not the flight's aircraft, or the flight went unheard
and this is its next one. Either way a take-off told now would be another
flight's. `matched` goes back to `origin`, `destination`, `originPos`,
`destinationPos`, `routeUnconfirmed` and `rejected` only, as for an aircraft
that is refused later (section 3); the address is not added to `rejected`.
Nothing is raised and the frame ends there; the next frame looks for the
flight again. On the ground another callsign changes nothing: an aircraft
at its destination's gate often shows its next flight already.

**Over**, next. When D is known, `airborneAt` is set, `eta(prev)` exists and
`R.at > due(prev) + LOST_AFTER_S` (the flight had time to arrive and be gone),
and R is any of:

- showing another callsign than `prev.callsign` (both in normal form, both
  present);
- airborne more than `TURNED_AWAY_OUTSIDE_NM` from D with a track more than
  `TURNED_AWAY_DEG` off the bearing to D;
- on the ground farther than `LANDED_NM` from D;

then the flight is over: `over` is true, the state is `probably_landed`,
`last` and `lastSeenAt` stay as they were, and, unless `landed` was already
reached, `landedAt = due(prev)` and `landed` is reached with
`certain` false and `timeEstimated` true. The frame ends there.

**`due(P)`**, when a flight should be down, is `P.at + eta(P)`, an `eta` that
cannot be worked out counting as 0, or `lastSeenAt` when that is later: only
an alert from the radar can make it later (section 6).

**Otherwise** `last` becomes R (its callsign in normal form) and
`lastSeenAt = R.at`, unless it is later already; `awaySince` is brought up to date (section 5); then the
first of these that applies:

| State | When |
|---|---|
| `landed` | R is on the ground within `LANDED_NM` of D, and `airborneAt` is set, or O is unknown, or R is farther than `LANDED_NM` from O. Unless `landed` was already reached and `landedAt` is there (after `probably_landed`: both stay): if `gap <= LANDED_SEEN_S`, `landedAt = R.at`; otherwise the landing was not seen, `landedAt = min(R.at, due(prev))` when there is an `eta(prev)`, else `R.at`, and the moment carries `timeEstimated` true. With no `prev` the landing was not seen. When `landed` was already reached, this one takes the place of its entry in `fired`, and is not raised |
| unchanged, `elsewhere` true | R is on the ground anywhere else and `airborneAt` is set. A state of `estimated` or `lost` becomes `airborne`: it has been heard, and nothing about it is an estimate any more |
| `waiting` | R is on the ground otherwise |
| `approach` | R is airborne within `APPROACH_NM` of D, and descending (`vrate <= APPROACH_DESCENT_FPM`) or the state was already `approach` |
| `airborne` | R is airborne otherwise |

Any airborne R sets `airborneAt = R.at` if it is empty, and clears
`elsewhere`. An airborne R after `probably_landed` or `lost` clears
`landedAt`; no moment is raised twice. So a flight taken for landed, heard in
the air again and then seen to land ends `landed` with the time it did.

An alert can know of something later than R (section 6), and an older position
undoes none of it:

- R airborne at or before `landedAt`, the state `probably_landed`: the state
  and `landedAt` stay, and there is no `etaS`;
- R airborne before `lastSeenAt`, the state `approach`: it stays `approach`;
- R on the ground before `airborneAt`: the state and `elsewhere` stay. It was
  still at its gate.

### Silent (no R)

A `probably_landed` flight stays so when `landedAt` is there and `last.at` or
later, or there is no `last`: silence is what a landed flight does.

**In the air by an alert's word alone** (section 6): the state is `airborne`
or `approach`, `elsewhere` is not true, and there is no `last` or it is on the
ground. Where the flight is is not known, so there is no estimate. It becomes
`lost` when `now` is more than `LOST_AFTER_S` after the latest of
`lastSeenAt`, `airborneAt` and, when it is `airborne` with O and D known,
`airborneAt + round(distance(O, D) / MATCH_CRUISE_KT * 3600)`. Until then
nothing changes. Here `now` is always the clock: there is no place to look at.

Otherwise nothing changes when there is no `last`, when `last` is on the
ground, or when `silence = now - lastSeenAt` is `ESTIMATE_AFTER_S` or less.
Else the first that applies:

| State | When |
|---|---|
| `probably_landed` | D known; `last` within `PROBABLY_LANDED_NM` of D; `last.gs` present and below `PROBABLY_LANDED_GS_KT`; `last.vrate <= APPROACH_DESCENT_FPM`, or `approach` has been reached; and `silence >= PROBABLY_LANDED_AFTER_S` when `last` was **low** (`last.altFt` is there and at most `PROBABLY_LANDED_ALT_FT`), else `silence >= PROBABLY_LANDED_HIGH_AFTER_S`. If `landedAt` is empty it is `lastSeenAt + 1` when low, else the later of that and `due(last)`. `landed` is reached with that time and `certain` false, unless it was already |
| `estimated` | `now <= due(last) + LOST_AFTER_S` |
| `lost` | otherwise |

A flight lost low was about to touch down, so it landed about when it was last
heard. One lost higher may be flying its way around to the runway, and be
heard again (one was, at 5,150 ft, nine minutes later), so it gets a longer
silence. A record's altitude is barometric and the airports have no elevation
here: at an airport about 2,000 ft up or higher no flight is ever low, and
every probable landing there takes the longer silence.

**What `now` is where aircraft are asked for, not heard.** A phone asks; it
does not hear every second. There a silent frame is run for a watch with
`now` set to the time of the newest answer that looked for the flight and did
not hold it: one that covered where the flight should be, or one that was
asked on that flight's behalf and came back whole. When nothing is going to
look for it, or no answer has held it for 720 s (twice the slowest pace a
flight in the air is asked about), `now` is the clock: a flight last heard
long ago is then an estimate, and is looked for where it should be, not
where it was. On a radar `now` is the clock.

`matched.lastSeenAt` is the time of the last position heard, never of an
estimate. It is `last.at`, unless an alert from the radar moved it on
(section 6).

## 5. Estimates

**`eta(P, gs, D)`**, in seconds from a position: nothing without D, without
a speed, or below `ESTIMATE_MIN_GS_KT`. With `L = distance(P, D)`:

```
round((max(0, L - ETA_SLOW_NM) / gs
       + (min(L, ETA_SLOW_NM) - min(L, ETA_FINAL_NM)) / min(gs, ETA_SLOW_KT)
       + min(L, ETA_FINAL_NM) / min(gs, ETA_FINAL_KT)) * 3600)
```

**`covered(L, gs, dt)`**: the distance flown in `dt` seconds with `L` to go,
by the same three bands in the same order: at `gs` until `ETA_SLOW_NM` is
left, then at `min(gs, ETA_SLOW_KT)` until `ETA_FINAL_NM` is left, then at
`min(gs, ETA_FINAL_KT)`; never more than `L`. So the estimate reaches the
destination when the time runs out.

**`estimate(last, D, now)`**, with `dt = now - last.at`:

- with no track, no speed, or a speed below `ESTIMATE_MIN_GS_KT`: the last
  position;
- with no destination, or turned away: carried along `last.track` by
  `gs * min(dt, ESTIMATE_NO_DEST_MAX_S) / 3600`;
- otherwise `d = covered(distance(last, D), gs, dt)`, laid out in two parts:
  along `last.track` for `d1 = min(d, gs * ESTIMATE_BEND_S / 3600)` to P1,
  then from P1 along the great circle toward D for
  `min(d - d1, distance(P1, D))`. It never passes D.

A frame gives:

- `estimate`: when the state is `estimated` or `lost`; nothing otherwise;
- `etaS`: heard and airborne, `eta(R)`; `estimated` or `lost`,
  `max(0, eta(last) - (now - last.at))`; nothing otherwise, and nothing where
  the `eta` cannot be worked out;
- the distance left, from the heard position or the estimate to D.

**Turned away.** On each heard position, in the air or on the ground, more
than `TURNED_AWAY_OUTSIDE_NM` from D (never when D is unknown): if its track is more than `TURNED_AWAY_DEG` off the bearing to D,
`awaySince` is set to `R.at` if it is empty; otherwise (no track included) it
is cleared. Nearer than that it is left as it is. The aircraft is turned away
when `last.at - awaySince >= TURNED_AWAY_S`.

**The projected path** runs from the heard or estimated position to D along
the great circle. It is shown when D is known, `routeUnconfirmed` is not
true, the state is `airborne`, `estimated` or `approach`, and the aircraft
is not turned away.

An estimate is always shown as one, never as a heard position.

## 6. Moments

### Flight watches

Each moment is reached at most once per watch, and recorded in
`matched.fired` whether the watch wants it or not. A frame **raises** a
moment only when it is reached in that frame, is in the watch's `moments`,
and is to be told. The moments one frame reaches are recorded, and raised,
in the order `took_off`, `heard`, `approach`, `landed`.

| Moment | Reached when | `at` |
|---|---|---|
| `took_off` | the first airborne position is heard (`airborneAt` was empty), and O is known. Within `TOOK_OFF_NM` of O it was seen. Farther out the time is worked out, `R.at - round(distance(O, R) / MATCH_CRUISE_KT * 3600)`, with `timeEstimated` true; it is always recorded, and told only when `now - at <= TOOK_OFF_LATE_S` | `R.at`, or the estimate |
| `heard` | a heard position has `antenna` true | `R.at` |
| `approach` | the state becomes `approach`; carries `etaS`, the `eta` of that position | `R.at` |
| `landed` | the state becomes `landed` (`certain` true; `timeEstimated` as section 4) or `probably_landed` (`certain` false; `timeEstimated` true when over) | `landedAt` |

Taxiing is never a moment. A `landed` after a `probably_landed` changes the
state and raises nothing.

### Aircraft watches: `near`, once a visit

The place is the radar's position for `place.kind` `radar`, the phone's for
`me`; with no position for it, and for the other kinds, nothing happens yet.

- A labelled record with a position no older than `MATCH_STALE_S`, within
  `place.nm` (or `NEAR_DEFAULT_NM`) of the place: if `nearAt` is empty or
  `R.at - nearAt >= NEAR_REARM_S`, a new visit begins: `visit` goes up by one
  (from 0 when empty), and `near` is reached with that `visit`. Then
  `nearAt = R.at`, unless that is earlier than it was: `nearAt` never goes
  back.
- A watch made on an aircraft that is inside the distance at that moment
  starts with `nearAt` set and `visit` 0: nothing is raised until it has been
  away for `NEAR_REARM_S` and comes back.
- Only the newest `fired` entry is kept.
- **A visit an alert has told of goes on.** When the `near` entry has no
  `visit` (an alert made it, below), nothing has been heard since
  (`nearAt` is the entry's `at`) and `R.at - nearAt` is `NEAR_ALERT_KEEP_S` or
  less, no visit begins, however long ago the alert was: the radar went on
  listening and told of no other, so this is the visit it told of. `nearAt`
  moves on, and from then the rule above counts as always. If the radar
  stopped listening in between, a second visit in that day is not told. This
  is for the phone: a radar that takes a watch from a phone's list first drops
  that entry, since it cannot know what it did not hear.

### The once-only key (#156)

One moment of one aircraft for one watch has one key, worked out the same way
on the phone and on the radar, so a moment that both reach is shown once:

`base64url(first 16 bytes of HMAC-SHA256(key: secret, message: M))` without
padding (22 characters), with

- for a flight watch,
  `M = "stratoscan-watch-moment-v2:" + moment + ":" + hex`;
- for an aircraft watch,
  `M = "stratoscan-watch-moment-v2:near:" + hex + ":" + floor(at / 3600)`,
  where `at` is the moment's time.

`hex` is the aircraft's address in lower case. `probably_landed` uses
`landed`, so a landing is told once, whichever comes first.

- The address is in it, so a flight that is matched to another aircraft can
  tell its moments again.
- The secret is 32 random bytes made on the phone for one watch, never copied
  to another. **An edit that drops the flight's aircraft (its number, its
  date, which day that is, or its airports) makes a new secret**: no moment of
  the old flight counts as one of the new. Any other edit keeps the secret.
- `visit` is not in it: the phone and the radar each count visits for
  themselves. Two visits begin at least `NEAR_REARM_S` apart, so no two share
  an hour. When the phone and the radar date one visit on either side of the
  hour, it can show twice.

### Applying an alert to the watch

The radar runs these rules on what its own antenna hears, and an alert says
what it found: `id` (the watch's), `moment`, `at`, `hex`, and where they apply
`reg`, `callsign`, `certain`, `timeEstimated` and `etaS`, with the key it came
with. The phone's own copy of the watch is brought up to date from it, in this
order. Several alerts are applied oldest first. Applying one twice changes
nothing more.

1. `id` is the watch's, and the moment is one its kind can reach (section 6).
   The key is worked out again from the watch's secret as it is now. If it
   differs, the watch was edited: the alert is ignored.
2. It is ignored if `hex` is in `matched.rejected`, or the watch already has
   another aircraft.
   A `near` for a type, or for a tail number with no address yet, is taken at
   the radar's word: those were added there, and the key is the watch's.
3. If `matched.hex` is empty it becomes `hex`, with `firstMatchedAt = at`, and
   `reg` and `callsign` (in normal form) if they were sent.
4. The moment is added to `fired` if it is not there, wanted or not.
5. `took_off` and `approach` set `airborneAt = at` if it is empty. When `at`
   is later than `lastSeenAt` and than `landedAt` (either may be empty), and
   the flight is not `landed` or over, the state becomes `airborne` or
   `approach`, and `landedAt` and `elsewhere` are cleared.
   `heard` may have been at the gate, so it sets no `airborneAt`; under the
   same conditions it turns `estimated` or `lost` into `airborne`, and leaves
   any other state.
6. `landed`, unless the phone already has a certain landing (the state is
   `landed`, or its `landed` entry is `certain`):
   - `certain` true: the state is `landed` and `landedAt = at`, however new
     `at` is, and the entry in `fired` takes the place of an uncertain one;
   - otherwise the state is `probably_landed` and `landedAt = at`, unless the
     flight is over, the phone has heard it later than `at`, or it is
     `probably_landed` with a `landedAt` already.
7. `lastSeenAt = at` when that is later, and never for a time that was worked
   out (`timeEstimated`, or a landing that is not `certain`). `last` is never
   made up: it stays the last position the phone itself heard. So `lastSeenAt`
   may be later than `last.at`, and a time to arrival is counted from
   `last.at` (section 5).
8. `near`: `hex` must be the watch's own. When there is no `near` in `fired`,
   or `nearAt` is empty, or `at` is later than `nearAt`, it becomes the one
   entry in `fired`, with no `visit`. `nearAt = at` when that is later.
   `matched.visit` is unchanged: it is the phone's own count.

## 7. Group matches

No engine runs this yet.

A group watch matches an aircraft whose `rare.group` is the watch's group,
inside the group's distance (`nm` in the shared table) of the watch's place.
A group whose `antennaOnly` is true matches only aircraft the antenna itself
hears. A group that is not `on` matches nothing until the person turns it
on. `silent` groups are never spoken, and `comingUp: false` keeps them out
of any list of what is on its way. In the table a group without these keys
has `antennaOnly` false, `silent` false and `comingUp` true.

An aircraft with no group, a private one and a hidden one match no group.

## 8. Expiry

A flight watch ends at the first of these that applies:

1. it landed: `matched.landedAt + FLIGHT_LANDED_KEEP_S`. A `probably_landed`
   flight has a `landedAt` too;
2. its schedule says it is cancelled (`schedule.status` is `cancelled`,
   section 14) and `schedule.from.sched` is there: `schedule.from.sched +
   FLIGHT_CANCELLED_KEEP_S`;
3. its schedule says it arrived (`schedule.status` is `arrived`, section 14)
   and `arr` is there (`schedule.to.revised`, else `schedule.to.sched`):
   `arr + FLIGHT_LANDED_KEEP_S`. This ends a flight the radar and the
   network never heard land;
4. it was matched and never landed: `matched.lastSeenAt +
   FLIGHT_LOST_KEEP_S`, using `matched.firstMatchedAt` when there is no
   `lastSeenAt`;
5. it was never matched: 00:00 UTC of `target.date` +
   `FLIGHT_UNMATCHED_KEEP_S`. That is the two days after its date the person
   was promised, the date itself, and half a day because the date has no
   time zone. When the date is missing or unreadable (not `YYYY-MM-DD` in
   the digits `0` to `9`, not a day in the calendar, or a year before
   1970), 00:00 UTC of the day of `created` stands in for it.

Aircraft, type and group watches never end on their own.

A watch is expired when `now >= expiresAt`. Expired watches are removed when
the list is loaded and when the app comes to the front; removing a watch
removes its secret.

## 9. Comparing engines

Matches, states, moments and refusals must be equal. A position may differ
by `TOL_NM`, a time by `TOL_S`. Expiry times are exact.

## 10. Where to look for a flight

A phone can only ask the public network about an area. These rules say which
areas, for a flight watch. Each area is an exact point and a reason; whoever
asks rounds it as the relay requires.

**The time a flight is looked for**, from first to last second:

| Watch | From | To |
|---|---|---|
| a departure date, O and D known | `T0 - DEPART_SLACK_S - GROUND_EARLY_S` | `T0 + 86,400 + DEPART_LATE_S + SEARCH_AFTER_S` |
| an arrival date, O and D known | `T0 - DEPART_SLACK_S - round(L / MATCH_CRUISE_KT * 3600) - GROUND_EARLY_S` | `T0 + 86,400 + DEPART_LATE_S` |
| only D known | `dayStart - MATCH_BEFORE_S` | `dayStart + MATCH_AFTER_S + SEARCH_AFTER_S` |
| a schedule with both times, `arr` not before `dep`, O and D known (section 14) | `dep - GROUND_EARLY_S - 3,600` | `arr + DEPART_LATE_S` |
| a cancelled schedule (section 14) | never | |
| no destination, no real date, or not a flight | never | |

The schedule rows come first: a watch they fit takes its time from them,
whatever its date says.

Outside that time, and for a watch that is `landed`, `probably_landed` or
over, nothing is asked.

**Asked again and again** (`waiting`), by the first row that fits:

| The watch | Areas |
|---|---|
| no aircraft yet | O (`origin`); nothing when O is unknown |
| its aircraft is known, but no position of it (an alert named it, section 6) | on `approach`, D (`destination`). Otherwise O in turn with each area that is asked once (below), as for one on the ground a while; those areas alone when O is unknown |
| its aircraft last heard on the ground | where it was heard (`last`) when `elsewhere` is true or O is unknown. Otherwise O (`origin`), and when it was heard there more than `SEARCH_GROUND_AFTER_S` ago (`now - last.at`), O in turn with each area of the list that is asked once (below): O, D (`destination`), O, the first `route` point, O, the next, and so on, one each turn |
| in the air (`airborne`, `approach`) | where it was last heard (`last`) |
| `estimated` | the estimate (`estimate`) |
| `lost` | the estimate, then the point `SEARCH_LOST_NM` on from it toward D (`ahead`, never past D), then the point `SEARCH_LOST_NM` back from it toward where it was last heard (`behind`, never past that place): one each turn. A lost flight's estimate has usually reached D, so `ahead` is then D itself and `behind` lies on the way it came. With no destination, or turned away, ahead and behind lie along `last.track`, `SEARCH_LOST_NM` each way; with no track either, the estimate alone |

**Asked once** (`firstLook`), for a watch with no aircraft yet, or with one
that has no position (on `approach`, D alone): D
(`destination`), then `n = min(SEARCH_ROUTE_MAX, ceil(L / SEARCH_STEP_NM) - 1)`
points (`route`) evenly spaced along the great circle from O to D, point `i`
of `n` at `L * i / (n + 1)` from O, given from the middle outward: nearest the
middle first, and of two equally near, the one nearer O. With O unknown, D
alone.

The destination and the route are asked once because a flight added while it
is already in the air is at neither end.

A flight matched at the gate whose take-off nobody heard is at neither end
either, and a position on the ground never becomes an estimate. So once its
aircraft has not been heard for `SEARCH_GROUND_AFTER_S`, the same areas take
turns with the origin. Every other question is still the origin, where an
aircraft that has only been quiet at its gate will be heard leaving. No
more is asked for this: the pace is the same (section 11).

## 11. How often the network is asked

One budget for all of a phone's watches. Only flight watches are ever asked
about. Every question is one area, asked with a reach of `BUDGET_REACH_NM`
(the widest that fits one of the relay's shared discs) and for a copy no
older than `BUDGET_MAX_AGE_S`.

| Name | Value | For |
|---|---|---|
| `BUDGET_MAX_AGE_S` | 120 | the oldest copy asked for |
| `BUDGET_REACH_NM` | 106 | how far round an area is asked: the widest that fits one of the relay's shared discs |
| `BUDGET_FIRST_LOOK_EVERY_S` | 30 | between two questions of a first look |
| `BUDGET_LOOK_AGAIN_S` | 600 | between two first looks of one watch |
| `BUDGET_BUSY_MIN_S` | 300 | the shortest wait after the relay says no |
| `BUDGET_QUOTA_MAX_S` | 3,600 | the longest wait when the allowance is used up |
| `BUDGET_FIRST_LOOK_FREE_S` | 3,600 | the time over which the first-look questions that cost no token are counted |
| `BUDGET_AGAIN_BUCKET` | 1 | tokens the bucket starts with when the budget is made again on a day it has already asked, with no time of its last question kept |
| `BUDGET_RADAR_BUCKET` | 3 | tokens the bucket holds, with a paired radar |
| `BUDGET_RADAR_REFILL_S` | 180 | one token comes back, with a paired radar |
| `BUDGET_RADAR_DAY` | 120 | questions in a UTC day, with a paired radar |
| `BUDGET_RADAR_WAITING_S` | 600 | pace: no aircraft yet, with a paired radar |
| `BUDGET_RADAR_GROUND_S` | 180 | pace: its aircraft on the ground, with a paired radar |
| `BUDGET_RADAR_AIRBORNE_S` | 180 | pace: in the air, with a paired radar |
| `BUDGET_RADAR_ESTIMATED_S` | 300 | pace: estimated, with a paired radar |
| `BUDGET_RADAR_LOST_S` | 600 | pace: lost, with a paired radar |
| `BUDGET_RADAR_FIRST_LOOK` | 6 | first-look questions that cost no token in any `BUDGET_FIRST_LOOK_FREE_S`, for all watches together, with a paired radar |
| `BUDGET_ALONE_BUCKET` | 2 | tokens the bucket holds, with no radar |
| `BUDGET_ALONE_REFILL_S` | 360 | one token comes back, with no radar |
| `BUDGET_ALONE_DAY` | 40 | questions in a UTC day, with no radar |
| `BUDGET_ALONE_WAITING_S` | 900 | pace: no aircraft yet, with no radar |
| `BUDGET_ALONE_GROUND_S` | 360 | pace: its aircraft on the ground, with no radar |
| `BUDGET_ALONE_AIRBORNE_S` | 360 | pace: in the air, with no radar |
| `BUDGET_ALONE_ESTIMATED_S` | 600 | pace: estimated, with no radar |
| `BUDGET_ALONE_LOST_S` | 900 | pace: lost, with no radar |
| `BUDGET_ALONE_FIRST_LOOK` | 4 | the same, with no radar |

Below, `BUCKET`, `REFILL_S` and the rest stand for the `BUDGET_RADAR_...` number
when the phone has a paired radar and the `BUDGET_ALONE_...` number when it
has none.

The budget is asked "what now?" at a time `now`, and answers with one
question or none:

1. **The day.** The count is for a UTC day, at first `floor(now / 86,400)`,
   and starts again at 0 when `floor(now / 86,400)` is after it. The day
   just before it is still its day: a clock set back a day and forward
   again starts nothing again. A clock set back further takes the count
   with it to its own day. The count, its day and `last`, the time of the
   last question that counted toward it, are kept between launches: bare
   numbers, with no flight and no place beside them.
2. **The bucket** starts full (`BUCKET` tokens) and keeps a time `since`,
   at first the time it was made. A budget made again with `last` kept
   (the app was started again) starts as if the bucket had been empty at
   `last`: one token for every whole `REFILL_S` in `now - last`, at most
   `BUCKET`, with `since` at `last` moved on by those whole `REFILL_S`
   (or `now` when it is full); and no free first-look question (rule 5)
   until `BUDGET_FIRST_LOOK_FREE_S` after `last`. A `last` after `now` (the
   clock was set back) gives no token, `since` at `now`, and no free
   question until `BUDGET_FIRST_LOOK_FREE_S` after `now`. One made with a
   count above 0 for its day and no `last` starts with
   `BUDGET_AGAIN_BUCKET` tokens instead, or `BUCKET` if that is fewer, and
   has no free first-look question until `BUDGET_FIRST_LOOK_FREE_S` after
   it was made. So starting the app again brings no token, and no free
   question, that a budget running all along would not have had. Each time
   it is asked: a `since` after `now` becomes `now`; for every whole
   `REFILL_S` in `now - since` a token comes back and `since` moves on by
   `REFILL_S`; it never holds more than `BUCKET`, and whenever it is full
   `since` becomes `now`.
3. Nothing is asked before the end of a wait the relay asked for (below), or
   once the day's count has reached `DAY`.
4. **What is asked again and again.** A flight watch whose `waiting` list
   (section 10) is not empty is due when it was never asked about, or its
   last question was at least its pace ago: `WAITING_S` with no aircraft yet
   or none heard, `GROUND_S` when its aircraft was last heard on the ground,
   `ESTIMATED_S` and `LOST_S` in those states, `AIRBORNE_S` otherwise. Of
   those due: a watch with an aircraft before one without; then the one asked
   about longest ago (never is longest); then the first in the list. If there
   is one and the bucket holds a token, it is asked: a token is taken, the
   day's count goes up, and the area is the next of its list in turn.
5. **What is asked once.** Otherwise, if no first-look question was asked in
   the last `BUDGET_FIRST_LOOK_EVERY_S`: of the watches with first-look areas
   left (a `firstLook` list is taken the first time it is not empty), the one
   with the fewest first-look questions asked since its list was taken, then
   the first in the list, is asked about its next one. So several flights
   added together take turns, and none waits for all of another's. It costs no token when fewer
   than `FIRST_LOOK` first-look questions were free in the last
   `BUDGET_FIRST_LOOK_FREE_S` (those asked at a time `t` with
   `now - t < BUDGET_FIRST_LOOK_FREE_S`), counted for all watches together;
   any other needs a token, and waits when there is none. Every one counts
   toward the day.
6. An area the app's own view already covers is marked as asked, at no cost,
   and the next choice is made. For a watch that is due this needs no token:
   its turn moves on to its next area and its pace starts again from `now`,
   and the next watch that is due is looked at. A covered first-look area is
   dropped from its list; it is not one of the free questions, does not count
   toward the day, and does not start the `BUDGET_FIRST_LOOK_EVERY_S` wait.

A watch's `firstLook` list is taken, and its time noted, the first time the
budget is asked while that list is not empty and no wait or cap stops it.
Its areas are asked only while the list is still not empty for the watch as
it is now: once the flight has an aircraft, has ended, or its time is past,
what is left of the list is kept and not asked.

**"Look again"** runs a watch's first look once more: its list is taken
afresh. Its questions are free only as far as rule 5 still allows; the rest
need tokens. It is refused when the watch's present first look was taken
less than `BUDGET_LOOK_AGAIN_S` ago, and allowed when it has none. Every
question still counts toward the day.

**A watch is forgotten** when it is removed, when its aircraft is dropped
and when the flight is edited: when it was last asked about, whose turn is
next and its first look all go, so it is due at once and its first look is
taken again. The free questions do not come back with it: they are counted
by the hour, not by the watch.

**What an hour can hold.** So in any hour at most `3600 / REFILL_S`
questions come from the bucket's refilling, `BUCKET` more from a full bucket
and `FIRST_LOOK` free ones: 29 with a paired radar and 16 with none, however
many flights are added, edited or looked for again, and however often the
app is started again (rule 2). The day's cap holds over all of it.

**A whole day, worked through.** The app asks these questions (#150).
`tests/test_app_watch_tracker.py` runs the app's tracker through one UTC day with the app on screen
throughout, a tick every 10 s, nothing covered by the map's own view and no
refusals, and checks that the day stops at `DAY` and no hour passes
`3600 / REFILL_S + BUCKET + FIRST_LOOK`. Questions in each hour, until the
cap:

| Flights | Paired, waiting | Paired, in the air | No radar, waiting | No radar, in the air |
|---|---|---|---|---|
| 1 | 8, then 6 an hour; 120 in hour 20 | 20 an hour; 120 in hour 6 | 6, then 4 an hour; 40 in hour 10 | 10 an hour; 40 in hour 4 |
| 3 | 24, then 18 an hour; 120 in hour 7 | 22, then 20 an hour; 120 in hour 6 | 15, 11, 10; 40 in hour 4 | 11, then 10 an hour; 40 in hour 4 |
| 10 | 28, 26, 26, 22; 120 in hour 5 | 22, then 20 an hour; 120 in hour 6 | 15, 14, 11; 40 in hour 3 | 11, then 10 an hour; 40 in hour 4 |

"Waiting" is never found: asked at its origin at its pace, after its first
look. "In the air" is found by the first question and asked about where it
was last heard at its pace. However many flights there are, once the first
looks are done no hour holds more than the bucket's refilling (20 an hour
paired, 10 alone) and what the bucket held, and the day's cap ends it. Nothing here was measured on a phone or
against a running relay.

**The relay says no.** "Busy": nothing is asked for
`max(BUDGET_BUSY_MIN_S, Retry-After)`. "The allowance is used up": nothing is
asked for its `Retry-After`, at least `BUDGET_BUSY_MIN_S` and at most
`BUDGET_QUOTA_MAX_S` (that long when it names no time). A `Retry-After` below
0 names no time. A wait is never made shorter by a later no.

## 12. Reading a flight number

What a person typed, with spaces and dashes removed and in upper case:

1. Three letters and then a digit: a **callsign**, when what follows the
   letters, with its leading zeros dropped as section 3 does (all zeros is
   `0`; `00A` is `0A`), is one to four
   digits, one to three digits and a letter, or one or two digits and two
   letters. The callsign is the letters and that number. Any other text that
   begins so is **invalid**.
2. Otherwise an airline's two-character code (two letters, a letter and a
   digit, or a digit and a letter), any zeros, then one to four digits and
   perhaps one letter: `XX 123` is code `XX`, number `123`. With a table from
   such codes to the three letters callsigns begin with, the answer is one
   callsign for each airline with that code (**airline**), or
   **unknown airline** when the table has none.
3. Anything else is **invalid**.

To show a number: three letters and then a digit get a space after the
letters; otherwise an airline code and then a digit get a space after the
code; anything else is shown as it stands.

**A scheduled airline's flight** is a callsign whose normal form is three
letters from the app's list of scheduled airlines and a number of the shapes
in rule 1. Only such a flight is ever asked about on the network, by route or
by area: any other is found only in what the map already shows. A person
could otherwise have a private aircraft with a company callsign looked for
across the country.

## 13. A flight's trail

Flight watches only. A heard position is kept when it is `TRAIL_MIN_S` or
more after the last one kept (the first always is). When that takes the
count past `TRAIL_MAX_POINTS`, the older half (the first `count / 2` points,
rounded down) is thinned to every other point, its first kept. A gap longer
than `TRAIL_GAP_S` between two kept points is drawn dashed. The file is
`{"v":1,"points":[[lat,lon,altFt,at],...]}`, positions to four decimals, the
altitude in whole feet, a missing altitude as `null`.

The app is closed for much of a flight. When it is opened again, or finds the
flight, it takes what the radar's antenna heard meanwhile (`/api/watch-trails`,
at home only, up to six hours back) under the flight's callsign. A leg ends at
the first position on the ground after one in the air, or when nothing is heard
for 30 minutes. The first leg in the air that ends at or after the flight was
first known is the flight's, up to its landing (`TRAIL_GAP_S` over) or now, and
none after it is. Time on the ground counts
from 30 minutes before the takeoff, or before the flight was first known if
that is earlier. A position goes in where no kept one is within `TRAIL_MIN_S`.

The projected path (section 5) is drawn through points every 20 nm along the
great circle, both ends included.

## 14. A flight with the airline's schedule

A phone that may look up flight times (`docs/flight-lookups.md`: only the
relay maintainer's own phones) keeps the airline's schedule with the watch,
as `schedule`, for at most six days from the relay's fetch. It changes
matching (section 3) in two places, the time a flight is looked for
(section 10) and its expiry (section 8). Everything else is unchanged, and
the refusals of section 2 come first, as always. The schedule is a hint for
these rules only: nothing of it is drawn on the map, and the watch's
airports and callsign never come from it (they come from the route records
or the person, as for a typed flight).

The rules read only these of it:

| Key | Holds |
|---|---|
| `schedule.status` | the relay's word; only `cancelled` and `arrived` are read |
| `schedule.from.sched`, `schedule.from.revised` | the scheduled and the revised departure, Unix seconds |
| `schedule.to.sched`, `schedule.to.revised` | the same for the arrival |

`dep` is `from.revised`, else `from.sched`; `arr` is `to.revised`, else
`to.sched`. **The schedule's times are used** when the watch has a
`schedule`, both `dep` and `arr` are there, `arr` is not before `dep`, and O
and D are known. The watch's date is then not needed: a watch with no date,
or one that cannot be read, is matched and looked for by the schedule alone.
Otherwise section 3 applies as it stands.

**A cancelled schedule** (`status` is `cancelled`) has no candidates at all,
and its flight is not looked for (section 10), whatever else is known: O,
D, the times or the date.

**By time.** Rule 6's test of the day becomes the flight's own times:

- for (a) and (b), `now` must lie from `dep - GROUND_EARLY_S` to
  `dep + DEPART_LATE_S`, both included;
- for (c), `at` must lie from `dep - DEPART_SLACK_S` to `arr + DEPART_LATE_S`,
  both included.

The date's `dateIs` is not used then: the schedule says which day it is. For
the same reason no `edge` doubt is raised. `unclear` (a level aircraft by
(b)) is still asked.

**No aircraft is picked by the schedule.** Rule 2, the watch's own
callsign, applies to every candidate, as in section 3: the schedule only
says when to look among the aircraft that show it. A watch with no callsign
has no candidate. Nothing of AeroDataBox names, places or labels an aircraft,
so the identification on the map never comes from it, and what was matched
stays the radar's and the network's own after the schedule is deleted. A
watch file from an earlier build may still hold `schedule.plannedHex`: it is
not read, and goes at the next save.

A hidden aircraft is never a candidate, whatever its callsign: rule 1 comes
first.

## 15. The list the radar gets

Where the relay allows the phone, it seals some of its watches for one radar:
the phone's main one. That is its first radar, until the person chooses
another. When it is unpaired with others still paired, nothing is sent until
the person picks one. That radar runs the rules above on what it knows.
`ios/StratoScan/Models/WatchAlertList.swift` picks them. A watch goes to be
told about when alerts for a closed app are on (off until the person turns
them on), it is not switched off (`alertsClosed`), and it is

- a flight with a callsign and a destination, not over, cancelled or landed
  (certain or probable), and with a moment it asked for still to come; or
- one aircraft with an address and `near`, about the radar, or about the
  phone while that radar is told where the phone is.

A flight goes to be shown on the radar's screen (#168), alerts or none, with
`show` true, when `showOnRadar` is true, it is not over or landed (certain or
probable; the airline's word alone doesn't end one whose aircraft is flying),
and it has either its aircraft's address or a callsign and a destination. An
aircraft of the person's own goes so too, by its address, but not one that was
added at the radar. One
that goes only for that has empty `moments`. A private flight's entry has no
`show`: a missing one means not shown.

What the radar does with the mark is in [watch-alerts.md](watch-alerts.md),
"Flights on the radar's screen": it runs these rules on a copy of its own,
which may also hear a flight by the public network (sections 10 and 11, one
budget for the radar). It raises nothing from that copy. A flight with no
callsign or destination is shown with no path and no landing time.

At most twenty go: those to be told about first, flights by date and then
aircraft, and those only shown last. When the airline's times are
used (section 14), `dep` and `arr` go along as `schedule.from.sched` and
`schedule.to.sched`, with `schedule.until`, six days from the relay's fetch:
the radar deletes them then, whatever else becomes of the list. Without them a
flight that leaves around midnight is an `edge` doubt, and a radar has nobody
to ask. Nothing else of the schedule goes. The note, the role, a saved place
and who added it never do, and a field the
radar could not read is left out, since it refuses a whole list for one. A
position alone never causes a new list (a flight that is shown and has just been
matched to its aircraft, or has just taken off, does), nor does the same schedule looked up
again, unless the radar could not have kept the last copy until
`arr + DEPART_LATE_S` and can keep this one.

A shown flight causes one, with the app open, when it is first shown, when its
aircraft is found or changes, and when it takes off.

An alert that opened is applied (section 6) before the phone's own rules run
again, and its moment is not raised a second time.

## 16. Turbulence ahead of a flight

What of the relay's forecast (`/v1/net/turbulence`) lies on a flight's way is
worked out by `ios/StratoScan/Models/Turbulence.swift` in the app and by
`turbulence_ahead` in `deploy/watchrules.py` on the radar, for the flights on
its screen. The app's file is the statement of it, and its numbers are not in
the fixture: `tests/test_radar_turbulence.py` compiles that file and holds both
to the same answers. Change one and the other changes with it.

## The fixtures

They use placeholders only: hexes `a000xx` (civil), `ae00xx` (inside the
US military address block) and `a0f0xx` (the hidden-list sample), flights
`DAL123` and `XXX123` (typed `XX 123`), tail `N12345`, unit
`stratoscan-000000`, RDU airport (35.8776, -78.7875), and made-up places:
`QQA` (33.5, -84.5), `QQB`, `QQG` (about 2,700 nm from RDU) and `QQF` (about
3,300 nm).

### `tests/fixtures/watch-rules.json`

| Key | Holds |
|---|---|
| `constants` | the pinned numbers above |
| `airports` | code to `[lat, lon]` |
| `expiry` | `{name, watch, now, expect: {expiresAt, expired}}`. `watch` is a whole record; `expiresAt` is a number or `null`, by section 8; `expired` is `expiresAt` is not `null` and `now >= expiresAt` |
| `refuse` | `{name, target, aircraft, expect}`. `target` is a record's `target`; `aircraft` is a core-feed record or `null`; `expect` is `"hidden"`, `"private_category"`, `"unknown_group"` or `null` (allowed), by section 2 |
| `cases` | sections 3 to 6: `{name, watch, places: {radar, me}, frames: [{now, aircraft: [...], expect}]}`. Each frame starts from the watch the frame before left; an empty `aircraft` list is silence. `expect` is checked after its frame, and a key left out is not checked |
| `search` | section 10: `{name, watch, now, expect: {window, waiting, firstLook}}`. `window` is `[first, last]` or `null`; an area is `[lat, lon, why]` |
| `budget` | section 11: `{name, radar, watches, start, tickS, hours, used, refusals, covered, lookAgain, forget, expect}`. The budget is made at `start` for that day with a count of `used` (0 when left out, and then with a full bucket), then asked "what now?" at `start`, `start + tickS`, ... for `hours` hours, with the same watches each time. A refusal `{at, why, retryAfterS}` is given to it before the first question at or after `at`; so is a "look again" `{at, watch}` (`watch` counts the case's watches from 0), and so is a watch being forgotten, `forget`: `{at, watch}`. `covered` lists the reasons (`origin`, `route`, ...) of the areas the app's own view is taken to cover throughout. `expect`: `asks` (questions in all), `firstLook` (of them, asked once), `perHourMax` (the most in any one of the run's whole hours), `dayCap`, and where given `sequence` (the run's first questions, each as `"watch:reason"`, in order) and `lookAgain` (whether each was allowed) |
| `keys` | section 6: `{secret, moment, hex, at, expect}` |
| `apply` | section 6: `{name, watch, alerts: [{key, alert}], applied, expect}`. The alerts are applied in turn, each to the watch the one before left; `applied` says which were for the watch, and one that was not leaves it as it was. `expect` is checked after the last: `state`, `hex`, `reached`, `fired` (whole) and `matched` as for a frame, and with `then` a silent frame is run at `then.now` and its `state` and `etaS` checked |
| `numbers` | section 12: a made-up `table`, and `{typed, expect, display}`; `expect.kind` is `callsign`, `airline`, `unknown_airline` or `invalid` |
| `scheduled` | section 12: made-up `airlines`, and `{callsign, expect}` |

What a frame's `expect` may hold:

| Key | Holds |
|---|---|
| `found` | `none`, `match` or `doubtful`; with `doubtful`, `doubt` and `among` (the addresses) |
| `hex` | `matched.hex` after the frame, or `null` |
| `state` | the state after the frame (`waiting` when the watch has none) |
| `estimate` | `[lat, lon]`, or `null` for none |
| `etaS` | seconds, or `null` for none |
| `pathShown` | whether the projected path is shown |
| `remove` | an aircraft watch that can no longer be watched |
| `raised` | the moments this frame raised, whole, in order; not a running list |
| `reached` | the moments in `matched.fired` after the frame, in order |
| `matched` | keys of `matched` after the frame; `null` means the key is not there |

A person's choice is never a frame: it is another case, whose watch starts
with `matched.hex` and `confirmed`, or `rejected`, already set.

The expected places and times were worked out from the formulas on this page
before either engine was written. Cases 38 to 42, the two `lost` searches
with the estimate at the destination, the budget cases from "one waiting and
one in the air, both due" to the three with the allowance used up, and four
of the numbers were added when the two engines were first run against each
other: each is a place where they had read this page differently. The page
was made to say one thing, and the case was worked out from it the same way.

Cases 50 to 58, the schedule searches and the cancelled expiries hold
section 14. Their numbers come from a reference calculation written from
section 14 alone. Cases 59 to 62 and the last two schedule searches were
added when the two engines were first run against each other on section 14:
each is a place the page left open (no date, a cancelled flight with only D
known, a watch with no callsign, the flight's callsign with only D known, a
schedule that lands before it leaves). Cases 50, 51, 56, 57, 61 and 62 once
held a planned aircraft matched by its address alone; they now hold that a
schedule never picks an aircraft. The page now says one thing for each.

Cases 43 to 49, the searches for a flight last heard on the ground long ago,
the budget cases after those above and the numbers with other digits and
spaces were added after a review of both engines. Some hold rules the review added (flying as another flight, one
record for an address, the ground search, the free questions by the hour,
which characters count). The others hold lines that both engines already
kept and no case would have missed: that a landed or finished flight never
changes, the two hours a waiting aircraft may be early, an old report for an
aircraft watch, and what is kept when a match is dropped. Their numbers come
from the same reference calculation, never from an engine.

No case marks an aircraft as hidden and gives it a registration, in its
records, in the callsign it shows or in the watch: a hidden aircraft is
never named, here either.

What the fixture cannot hold without odd text among its placeholders, each
engine's own test holds against the other: one normal form for callsigns
with other digits, other spaces and joined marks, that none of them is a
scheduled airline's flight, that a date in other digits or before 1970 is
unreadable, and that an address in capital letters is the same address.

### `tests/fixtures/watch-seal.json`

How a watch list and an alert are sealed, so that the relay that carries them
can read neither: one of each, byte for byte, with made-up keys.
`deploy/watchbox.py` says what each part is; `ios/Shared/WatchAlertBox.swift`
is the phone's side.

### `tests/fixtures/notable-cases.json`

Why an aircraft is notable, which group it is in, and whether it is hidden:
one set of cases for `deploy/labels.py`, the page (`index.html`) and the
app's decoding of the feed.

Inputs of a case:

| Key | Holds |
|---|---|
| `hex` | the aircraft's address |
| `typeCode` | its ICAO type designator, or `null` when unknown |
| `dbFlags` | the number on the raw aircraft record (readsb's, or the relay's for a network aircraft). Absent: none |
| `flagString` | element 2 of the aircraft's row `[reg, typeCode, flagString, desc]` in the radar's installed aircraft database. Absent: the row has none |
| `priorVisits` | visits recorded before this one. The radar's count, which includes this visit, is `priorVisits + 1`; the page's `priorTotal` is `priorVisits` |
| `catalogueBigEnough` | the sighting catalogue holds at least `RARE_FIRST_MIN_CATALOGUE` aircraft |

`notable`, at the top of the file, is the plane-alert-db list every case
runs against: hex to `[category, kind, operator, type]`. In every case the
radar knows its flag source; what happens when it has none is not in these
cases.

How `expect` is worked out:

1. `flags = ((dbFlags or 0) | parse(flagString)) & 12`. `parse` reads a
   string of one to four characters, each `0` or `1`, by position: index 0
   is 1 (military), 1 is 2 (interesting), 2 is 4 (PIA), 3 is 8 (LADD). A
   short string counts as padded with `0`. Anything else is 0.
2. `hidden = flags != 0`. A hidden aircraft has `kind` and `group` `null`,
   `private` false, `alerts` false.
3. `kind`, the first that applies: `notable` (the hex is listed);
   `military` (the hex is in a military address block); `type` (the type is
   in `NOTABLE_TYPES`); `first` (`priorVisits == 0` and
   `catalogueBigEnough`); else `null`.
4. `private` is true when `kind` is `notable` and the category is in the
   table's `private` list. `group` is then `null`, whatever the type.
5. `group`, when not private, the first that applies: the table's
   `typeOverrides[typeCode]`; then by `kind`: `categories[category]` (`null`
   for an ungrouped category and for one the table does not have),
   the table's `military`, `types[typeCode]`, the table's `first`.
6. `alerts = kind is not null and not private and (group is null or the
   group is on)`.

`feed` is the core-feed record for the same aircraft, heard by the antenna:

- `dbFlags` is `flags`, a number in every case here. A real radar with no
  flag source sends `null`, which means "not known", never "clear";
- `type.code` is `typeCode`; `sightings.total` is `priorVisits + 1`;
- hidden: `rare` and `notable` are both `null`;
- otherwise `notable` is `{category, label}` when the hex is listed (the
  label is `NOTABLE_LABELS[category]`, or the category itself when the table
  of labels does not have it), and `rare` is `null` or
  `{kind, label, operator, group, private}`. Its `label` is
  `NOTABLE_LABELS[category]` (or `Notable aircraft`), the address block's
  operator, `NOTABLE_TYPES[typeCode]`, or `Never seen here before`. Its
  `operator` is element 2 of the listing when that is not empty, else `null`;
- a feed record never has an `alerts` key. Whether a reason alerts is worked
  out by whoever asks, with rule 6.

`flagStrings` and `shardEntries` pin the flag reader alone. In both, `flags`
is the value read **before** the mask (so `"10"` is 1) and `hidden` is
`flags & 12 != 0`. `error`, where a row has it, says whether the value counts
as one that could not be read; rows without it (`""`, `null`) pin only the 0.
A database entry that is not a list, or is a list that is not an aircraft's
row, reads as 0.

`hiddenSample` says what `tests/fixtures/hidden-sample.json` must answer for
each hex: 8 (LADD), 4 (PIA), 12 (both) or 0 (not in it).

### `tests/fixtures/hidden-sample.json`

The shape of a radar's own list of hidden addresses. A radar reads the list
if it is there. `deploy/aircraft-flags.py` writes it, weekly, from
tar1090-db's `aircraft.csv.gz`, keeping only the addresses flagged LADD or
PIA; `tests/test_aircraft_flags.py` checks that what it writes reads back
through `labels.HiddenDb` to the answers in `hiddenSample`:

```json
{"v":1,"source":"tar1090-db","built":1766000000,"rows":650006,
 "ladd":"a0f001a0f002...","pia":"a0f010..."}
```

`ladd` and `pia` are lower-case six-digit addresses, sorted and joined with
nothing between them. `rows` is how many aircraft the source held; `built` is
when the list was made. An address may be in both. The sample is tiny on
purpose; it shows the shape, not a plausible size.
