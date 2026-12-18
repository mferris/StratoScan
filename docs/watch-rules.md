# Watch rules

A watch is something a person asked the app to keep an eye on: a flight, one
aircraft, a type, or a notable group. This page is the one statement of the
rules that decide what a watch matches, where the aircraft is thought to be,
and which moments it has reached (#154). Each engine that runs them (Swift
in the app, and later Python on the radar) is checked against the same
fixture, `tests/fixtures/watch-rules.json`, so the copies cannot drift.
Only the Swift code exists and is checked today. The radar's
screen does not run the rules; it draws what the radar works out.

What is pinned by the fixture today: the record (1), refusals (2) and expiry
(8). Matching, states, estimates, moments and group matches (3 to 7) are the
outline the engines will be built to; a number there marked *proposed* is not
pinned until the fixture's `cases` hold it.

Every number has a name, the same in each engine.

| Name | Value | Pinned |
|---|---|---|
| `HIDDEN_MASK` | 12 (4 PIA, 8 LADD) | yes |
| `FLIGHT_LANDED_KEEP_S` | 86,400 (one day) | yes |
| `FLIGHT_LOST_KEEP_S` | 172,800 (two days) | yes |
| `FLIGHT_UNMATCHED_KEEP_S` | 302,400 (three and a half days) | yes |
| `MATCH_BEFORE_S` | 43,200 | proposed |
| `MATCH_AFTER_S` | 129,600 | proposed |
| `MATCH_ORIGIN_NM` | 50 | proposed |
| `MATCH_ROUTE_NM` | 100 | proposed |
| `MATCH_HEADING_DEG` | 90 | proposed |
| `ESTIMATE_AFTER_S` | 60 | proposed |
| `LOST_AFTER_S` | 1,800 | proposed |
| `TURNED_AWAY_DEG` | 90 | proposed |
| `TURNED_AWAY_S` | 300 | proposed |
| `NEAR_DEFAULT_NM` | 10 | proposed |
| `TOOK_OFF_NM` | 10 | proposed |
| `APPROACH_NM` | 50 | from #154 ("about 50 nm") |
| `APPROACH_DESCENT_FPM` | -300 | proposed |
| `LANDED_NM` | 5 | proposed |
| `PROBABLY_LANDED_NM` | 10 | proposed |
| `PROBABLY_LANDED_ALT_FT` | 3,000 | proposed |
| `PROBABLY_LANDED_GS_KT` | 200 | proposed |
| `PROBABLY_LANDED_AFTER_S` | 300 | proposed |
| `TOL_NM` | 0.1 | yes (comparison only) |
| `TOL_S` | 1 | yes (comparison only) |

## 1. Inputs

The rules are pure: everything they use is passed in, the time included.

- **A watch**, as the app's file holds it (below).
- **Aircraft**, each a record in the shape of the radar's core feed
  (`/api/aircraft`): `hex`, `source` (`antenna` or `network`), `flight`,
  `lat`, `lon`, `alt`, `gs`, `track`, `vrate`, `seenPos`, `dbFlags`, `type`,
  `rare`, `notable`. A record from an older radar has no `dbFlags`, and its
  `rare` has no `group` or `private`.
- **Places**: the radar's position, the phone's, a saved place, and airports
  by code. Each is `[lat, lon]`.
- **`now`**, in whole Unix seconds. All times are whole Unix seconds.
- **The shared group table**, `shared/notable-groups.json`.

### The record

```json
{"id": "00000000-0000-4000-8000-000000000001",
 "created": 1767884400,
 "target": {"kind": "flight", "number": "DAL123", "date": "2026-01-10", "callsign": "DAL123"},
 "role": "meeting",
 "place": {"kind": "saved", "name": "RDU airport", "lat": 35.8776, "lon": -78.7875},
 "moments": ["approach", "landed"],
 "showOnRadar": true,
 "secret": "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=", "note": "notsecret placeholder note",
 "matched": {"hex": "a00001", "reg": "N12345", "callsign": "DAL123",
             "origin": "ATL", "destination": "RDU", "state": "approach",
             "firstMatchedAt": 1768068000, "lastSeenAt": 1768075200}}
```

| Key | Holds |
|---|---|
| `id` | a UUID |
| `created` | when it was added |
| `target.kind` | `flight`, `aircraft`, `type` or `group` |
| `target.number`, `target.date`, `target.callsign` | a flight: its number as typed (upper case, no spaces), its date as `YYYY-MM-DD` with no time zone, its callsign |
| `target.hex`, `target.reg`, `target.callsign` | an aircraft: its address (six lower-case hex digits), registration or callsign |
| `target.typeCode` | a type: the ICAO designator |
| `target.group` | a group: its id in the shared table |
| `role` | flights only: `on_it`, `meeting` or `following` |
| `place.kind` | `radar` (with `unit`), `me`, `saved` (with `name`, `lat`, `lon`) or `open` (only while the app is open) |
| `moments` | any of `took_off`, `heard`, `near`, `approach`, `landed`; kept in that order, none twice |
| `showOnRadar` | whether the radar's screen may show it. By default true only for a flight with role `on_it` or `meeting`; always false for a group |
| `secret` | 32 random bytes in base64, made on the phone, for the once-only key of section 6 |
| `note` | the person's own words; never leaves the phone |
| `matched` | what the rules have filled in: `hex`, `reg`, `callsign`, `origin`, `destination`, `state`, `firstMatchedAt`, `lastSeenAt`, `landedAt` |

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

## 3. Matching a flight

A flight watch names a flight number and a date; the aircraft flying it is
not known until it is heard. An aircraft matches when all of these hold:

- its callsign equals the watch's callsign (upper case, spaces removed).
  Callsigns may hold letters after the digits (`BAW12AB`); they are compared
  whole;
- `now` is inside the flight's window: from `MATCH_BEFORE_S` before 00:00 UTC
  of the watch's date to `MATCH_AFTER_S` after it. The date has no time zone,
  so the window is wide enough for any; it is also what lets yesterday's late
  flight still match after midnight;
- it is placed like that flight: within `MATCH_ORIGIN_NM` of the origin, or
  within `MATCH_ROUTE_NM` of the great circle from origin to destination;
- it is heading for the destination: its track is within `MATCH_HEADING_DEG`
  of the bearing to it. An aircraft on the ground near the origin passes
  this without a track;
- it is not refused (section 2).

**Never the callsign alone.** The same number flies several legs a day; the
leg is told apart by origin, destination and heading. When origin and
destination are unknown, nothing matches yet.

Once matched, the watch keeps the aircraft's `hex` and follows that address,
whatever callsign it shows next, until the watch ends.

Aircraft, type and group watches match on their own key: the `hex` (or the
registration or callsign) of an aircraft watch, `type.code` of a type watch,
`rare.group` of a group watch (section 7).

## 4. States

| State | Means |
|---|---|
| `waiting` | nothing has matched yet |
| `airborne` | matched, and a position was heard within `ESTIMATE_AFTER_S` |
| `estimated` | matched, silent for longer than `ESTIMATE_AFTER_S`; its place is worked out (section 5) |
| `approach` | within `APPROACH_NM` of the destination and descending |
| `landed` | seen on the ground near the destination |
| `probably_landed` | lost low and slow near the destination |
| `lost` | silent for longer than `LOST_AFTER_S`, and not near the destination |

`matched.lastSeenAt` is the time of the last position heard, not of the last
estimate.

## 5. Estimates

After `ESTIMATE_AFTER_S` of silence the position is an estimate:

- it starts from the last position, speed over the ground and track heard;
- it moves at that speed, its heading bending toward the destination, and
  never passes the destination;
- the time to arrival is the distance left divided by the speed over the
  ground;
- the projected path runs from the estimate to the destination. It is
  dropped when the aircraft was last heard heading more than
  `TURNED_AWAY_DEG` off the bearing to the destination for `TURNED_AWAY_S`:
  it is going somewhere else.

An estimate is always shown as one, never as a heard position.

## 6. Moments

Each moment is raised at most once per watch. Its once-only key is made from
the watch's `secret` and the moment, so a moment worked out on the phone and
on the radar is one moment (#156).

| Moment | When |
|---|---|
| `heard` | the radar's own antenna hears the matched aircraft (`source` is `antenna`) |
| `near` | it is within the watch's distance of the watch's place: the radar, the phone, or the saved place. `NEAR_DEFAULT_NM` unless the watch says otherwise |
| `took_off` | its first airborne position within `TOOK_OFF_NM` of the origin |
| `approach` | within `APPROACH_NM` of the destination, descending faster than `APPROACH_DESCENT_FPM`, with a time to arrival |
| `landed` | on the ground within `LANDED_NM` of the destination; or `probably_landed` when it was last heard within `PROBABLY_LANDED_NM` of it, below `PROBABLY_LANDED_ALT_FT` and `PROBABLY_LANDED_GS_KT`, and has been silent for `PROBABLY_LANDED_AFTER_S` |

Taxiing is shown as information and is never a moment.

## 7. Group matches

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
2. it was matched and never landed: `matched.lastSeenAt +
   FLIGHT_LOST_KEEP_S`, using `matched.firstMatchedAt` when there is no
   `lastSeenAt`;
3. it was never matched: 00:00 UTC of `target.date` +
   `FLIGHT_UNMATCHED_KEEP_S`. That is the two days after its date the person
   was promised, the date itself, and half a day because the date has no
   time zone. When the date is missing or unreadable (not `YYYY-MM-DD`, or
   not a day in the calendar), 00:00 UTC of the day of `created` stands in
   for it.

Aircraft, type and group watches never end on their own.

A watch is expired when `now >= expiresAt`. Expired watches are removed when
the list is loaded and when the app comes to the front; removing a watch
removes its secret.

## 9. Comparing engines

Matches, states, moments and refusals must be equal. A position may differ
by `TOL_NM`, a time by `TOL_S`. Expiry times are exact.

## The fixtures

All three use placeholders only: hexes `a000xx` (civil), `ae00xx` (inside the
US military address block) and `a0f0xx` (the hidden-list sample), flight
`DAL123`, tail `N12345`, unit `stratoscan-000000`, and RDU airport
(35.8776, -78.7875).

### `tests/fixtures/watch-rules.json`

| Key | Holds |
|---|---|
| `constants` | the pinned numbers above |
| `airports` | code to `[lat, lon]` |
| `expiry` | `{name, watch, now, expect: {expiresAt, expired}}`. `watch` is a whole record; `expiresAt` is a number or `null`, by section 8; `expired` is `expiresAt` is not `null` and `now >= expiresAt` |
| `refuse` | `{name, target, aircraft, expect}`. `target` is a record's `target`; `aircraft` is a core-feed record or `null`; `expect` is `"hidden"`, `"private_category"`, `"unknown_group"` or `null` (allowed), by section 2 |
| `cases` | empty until the engines are built. Each will be `{name, watch, radar, place, frames: [{now, aircraft: [...]}], expect: {match, state, estimate: {lat, lon}, etaS, moments: [{moment, at}]}}` |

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
