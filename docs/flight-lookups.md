# Flight lookups: flight times and search from AeroDataBox

**Off in the app since 2026-12-31.** The app no longer asks for flight times or
searches them, on any phone, and clears any that an earlier version saved. The
switch in Settings and the credit went with them. The code is kept behind one
constant, `FlightSearch.looksUpTimes`. The rest of this page describes it with
that on, and the relay's part, which still answers earlier versions of the app
where a key is set.

The relay can look up a flight's airline times (scheduled and expected times,
terminal, gate, status, the planned aircraft's model) and search flights by number or
by route, from [AeroDataBox](https://aerodatabox.com). The app uses it for
"Add a flight" and for a saved flight's times. This page is the contract
between the relay (`relay/src/flights.js`) and the app
(`ios/StratoScan/Networking/FlightLookupClient.swift`,
`ios/StratoScan/Models/FlightSearch.swift`), and what the maintainer of a
relay has to do to turn it on.

Nothing here works until a relay's maintainer sets a key. Without one the
relay answers every question with `unconfigured`, and the app adds flights
exactly as before, with the route from VRS.

## The rules this follows

The maintainer decided (2026-12-18) to use AeroDataBox only in a way with no
chance of going against its terms, without asking AeroDataBox for anything.
So, and the code holds each of these:

1. **Only the maintainer's own phones.** A phone gets AeroDataBox data only
   when it is marked as the maintainer's own on `/fleet` ("Mine", the
   `owner_phones` list) and is paired with a radar. Every other phone is
   refused `not_enabled`, and the app falls back to the free route lookup.
   There is no setting that opens it to anyone else: that would need
   AeroDataBox's written permission and a change to the code.
2. **Nothing is stored on the relay that it can read.** Each question is passed through:
   asked, trimmed to the fields the app shows, answered and forgotten. No
   database row, no Cache API entry and no KV value ever holds an answer, a
   board, a flight number or an airport. The relay keeps only counters, as
   numbers: the month's units and each day's shares.
3. **Never on the live radar map.** AeroDataBox's data never shows on the
   map: not in the chip, a mark, a label, the path or a banner over the map.
   Times and status show in the list of flights, the search screens and the
   flight's own page. Delays, gate changes and cancellations are told at the
   top of the list and on the flight's page, never as a banner over the map.
   A flight added from a search takes only its number and day; its airports
   and route come from the route records or the person, as for a typed
   flight, and its callsign is read from its number. Nothing from
   AeroDataBox ever picks the aircraft on the map: the relay never passes
   the planned aircraft's address, and only the flight's own callsign (or
   the person's "Track this flight") matches an aircraft. The schedule's
   times only say when to look among aircraft showing that callsign, on the
   phone and, for alerts with the app closed, on the maintainer's own radar
   (rule 4).
4. **Six days on the phone, for everyone.** The phone deletes everything
   from AeroDataBox six days after the relay fetched it, whatever the role
   ("I'm on it", "I'm meeting it" or "Just following"), and at once on any
   unpairing, when the flight is deleted, or when the phone may no longer
   have flight times. The six days hold however long the app was closed:
   the list drops what is older when it is loaded and each time the app
   comes to the front, before anything is shown, and while it is open.
   With watch alerts for a closed app on, a flight's departure and arrival
   times (nothing else) also go in the locked list to the one radar the
   maintainer chose. They carry the same six days, and the radar deletes them
   then, or with the list. The relay holds that list, which it can't open, for
   up to 7 days after its last update.
5. **Free and non-commercial, through RapidAPI only.** AeroDataBox's free
   plan on RapidAPI, never its API.Market listing (business use only) and
   never a plan that bills past its units. The credit "Flight times:
   AeroDataBox" is always shown where its data shows and in About & credits,
   with "Informational only. Not for navigation or safety." No bulk
   lookups, no export and no sharing of the raw answer: a lookup is only
   for a flight the maintainer watches or searches for.

## How this relay uses AeroDataBox

In plain words, for anyone who asks (the flight service may ask a subscriber
to describe their use once a year):

- StratoScan is a free, open-source app for people who own a home ADS-B
  radar. It has no ads and nothing to buy.
- One relay holds one key, the maintainer's own, as a server secret, on
  AeroDataBox's free plan through RapidAPI. Radars and phones never call
  AeroDataBox and never see the key.
- Only the maintainer's own phones may ask. Nobody else gets anything from
  AeroDataBox.
- A phone asks one of four narrow questions: a flight number on one day; the
  days near a day that a number flies; the nonstop flights from one airport to
  another in part of a day; or whether lookups are on. The relay builds every
  call to AeroDataBox itself from checked values.
- The relay passes on only the fields a screen shows, never the whole answer,
  never a whole airport board, never a registration and never a position.
- The relay keeps nothing of any answer. The phone keeps a flight's times for
  at most six days, and never shows them on the map. The maintainer's own radar
  can hold a flight's departure and arrival time for the same six days, in
  memory only, to know which day's flight it hears. It never shows them. They
  reach it in a locked list the relay holds but can't open.
- The times are informational only, for someone following a flight they care
  about. Not for navigation or safety.

## Search in the app

Since 2026-12-31 the app never searches AeroDataBox. The magnifier on the map
finds a place, an aircraft or a flight by its route, in the same words and with
the same results as the radar's own screen, on every phone alike. "Add a
flight" in My flights and aircraft is the same search without the place, on
both: "By its number" (a flight number opens the form at once, a tail number is
looked for) or "By its route". There a flight on the map now opens the form
too, where the magnifier would follow it. Flights by route come from Virtual Radar
Server's records, in the app (`FlightRoutes.swift`, `scripts/flight-routes.py`).
The search with the airline's times is still in the code, off:
`FlightSearch.looksUpTimes`.

## The endpoint

`POST /v1/flights`, signed by a phone (`X-FR-Phone`, as every phone request
is), with a JSON body. Any other method is 404. A signed request is accepted
once (409 for a copy). Everything below is the relay's promise to the app.

### The four questions

| `ask` | Body | Upstream units |
|---|---|---|
| `status` | `{"ask": "status"}` | 0 |
| `find` | `{"ask": "find", "number": "XX123", "date": "2026-01-10", "by": "number"}` (`by`: `number` or `callsign`) | 2 |
| `days` | `{"ask": "days", "number": "XX123", "date": "2026-01-10"}` | 2 |
| `route` | `{"ask": "route", "from": "RDU", "to": "QQA", "part": "rest"}`, or with `"date"` and `"part": "early"` or `"late"` | 2 a part |

A refresh of a saved flight adds `"for": "watch"`. The body holds only `ask`,
`number`, `date`, `by`, `from`, `to`, `part` and `for`; every other key is
ignored, and nothing from the phone reaches AeroDataBox except the checked
values.

The checks, each refused as 400 `bad_request` at no cost:

- `number`: spaces and dashes removed, upper case. By number: a two-character
  airline code or a three-letter ICAO prefix, then 1 to 4 digits and an
  optional letter (`XX 123`, `XX0123` and `XX123` are one number; `XXX123` is
  accepted). By callsign: three letters, then 1 to 4 digits and up to two
  letters (`XXX12AB`). Leading zeros of the digits are dropped. `days` takes
  the number form only.
- `from`, `to`: three letters (IATA) or four (ICAO), not the same. The app
  sends the IATA code when it has one.
- `date`: a real day, `YYYY-MM-DD`, from two days before today (UTC) up to
  `ADB_DAYS_AHEAD` days ahead. A day further ahead is 400 `out_of_range` with
  `daysAhead`, and nothing is spent on it.
- `part`: `rest` takes no `date` and means "from 2 hours ago to 10 hours from
  now at that airport". `early` (00:00 to 11:59, the airport's time) and
  `late` (12:00 to 23:59) need a `date`.
- `days` covers the seven days from `date - 3` to `date + 3`.

### Who may ask

In this order, cheapest first: the per-address limits every write has; the
signature and the key's own limit; then **the maintainer's own phones**. A
phone may ask only when it is in `owner_phones` (marked "Mine" under "Your
phones" on `/fleet`, the same list that lets a managed radar join the
tailnet), it is still paired with a radar, and its key is not a radar's.
Anything else is 403 `not_enabled`, which the app treats as "not
available": "Add a flight" is then the search above and the form with the route from VRS. Only a
refusal is remembered (for a minute, in memory, so a phone just marked "Mine" may wait that long); a yes is read again on
every request, so marking a phone "Not mine" or unpairing it closes it at
once. `status` goes through the same
gate, so it is how the app learns, at no cost, whether to offer search.

There is no other switch. The old per-radar and per-phone On and Off, and
`ADB_PHONES_PER_RADAR`, are gone, and nothing at `/fleet` can open flight
times to another phone. Opening it to anyone else needs AeroDataBox's
written permission and a change to this code.

At `/fleet`, the section "Flight times (AeroDataBox)" says whether a key is
set (never the key), this cycle's units against the cap, the calls made and
refused, and the maintainer's phones by the name each phone gave, with
whether it gets flight times (it does while paired with a radar). It has no
form or button, and never shows a flight, a route or a phone id.

### The answers

Every 200 answer is `{source, ask, fetched, stale, ...}`:

```json
{
  "source": { "id": "aerodatabox", "name": "AeroDataBox", "url": "https://aerodatabox.com",
              "credit": "Flight times: AeroDataBox", "required": true },
  "ask": "find", "fetched": 1768023000, "stale": false,
  "legs": [ {
    "number": "XX 123", "callsign": "XXX123",
    "airline": { "name": "Example Air", "iata": "XX", "icao": "XXX" },
    "codeshare": "operator",
    "status": "delayed",
    "from": { "iata": "QQA", "icao": "KQQA", "name": "Example Field", "city": "Exampleton",
              "tz": "America/New_York", "offset": -300,
              "sched": 1768050300, "revised": 1768051260,
              "terminal": "2", "gate": "C19", "live": true },
    "to":   { "iata": "RDU", "icao": "KRDU", "name": "Raleigh–Durham", "city": "Raleigh/Durham",
              "tz": "America/New_York", "offset": -300,
              "sched": 1768054800, "revised": 1768055460,
              "gate": "B7", "belt": "9", "live": true },
    "aircraft": { "model": "Example 320" }
  } ]
}
```

Every key, and only these:

| Key | Holds |
|---|---|
| `source` | `id`, `name`, `url`, `credit`, `required` (always true: the free plan needs the credit), and `notice` when the data came with one (an `attribution`, `copyright` or `notice` field, passed on as it was) |
| `ask` | the question |
| `fetched` | when the relay got this answer from AeroDataBox: just now, since nothing is kept. The phone dates its copy by it |
| `stale` | always false: the relay keeps no copy to serve |
| `legs` | `find`: the legs found that day; `[]` is "nothing that day" (AeroDataBox's 204) |
| `days` | `days`: the days in the window the number flies, `["2026-01-09", "2026-01-11"]` |
| `part`, `window`, `flights` | `route`: the part asked; `window` `{from, to, tz}`, the stretch of time the board covered; `flights`, the departures bound for `to`, sorted by scheduled departure, at most 60 |

A leg:

| Key | Holds |
|---|---|
| `number` | as the airline sells it, `"XX 123"` |
| `callsign` | when given |
| `airline` | `name`, `iata`, `icao`, each when given: the airline that owns the number |
| `codeshare` | `operator` (`IsOperator`), `marketing` (`IsCodeshared`) or `unknown` |
| `status` | one of `unknown`, `scheduled` (`Expected`), `check_in`, `boarding`, `gate_closed`, `departed`, `en_route`, `approaching`, `delayed`, `arrived`, `cancelled` (`Canceled`), `maybe_cancelled` (`CanceledUncertain`), `diverted` |
| `from`, `to` | `iata`, `icao`, `name` (shown when there is no city), `city`, `tz` (IANA), `offset` (minutes, from the scheduled time's local value), `sched`, `revised`, `terminal`, `gate`, `belt` (`to` only), `live` (the end's `quality` holds `Live`). Each only when given |
| `aircraft` | `model`. Never the aircraft's address or registration: nothing from AeroDataBox picks an aircraft on the map |

Times are Unix seconds, read from the `utc` values (`YYYY-MM-DD HH:mm[:ss]Z`,
with a space or `T`). A time that does not parse is left out: the relay never
guesses one. Left out on purpose: `reg`, `location`, `flightPlan`, images,
`predictedTime`, `checkInDesk`, `runway`, `greatCircleDistance`,
`lastUpdatedUtc`, and anything not named here. `name` is the airport's short
name, else its name; `city` its municipality. `live` is always there, true or
false. Two legs with the same number, origin and scheduled departure are one:
the one with more filled values is kept (the first of two equally full). Legs
are sorted by scheduled departure, a leg without one last. A board row's
`from` carries the asked airport's code when the row leaves it out. A key
that holds nothing is left out.

`status` answers `{"ask": "status", "enabled": true, "route": true,
"near_only": false, "daysAhead": 180, "source": {...}}`. `route` is false
from the 70% stop; `near_only` is true from the 80% stop (and stays true past
92%, when every search is refused `quota`).

### Refusals

`{error, reason}`, with words the app shows as they are. The app adds a time
or day from `resets` or `resumes` in the phone's own words.

| Status | `reason` | When | Retry-After | Extra | Words |
|---|---|---|---|---|---|
| 400 | `bad_request` | the checks above, or AeroDataBox's 400 | | | "The flight service didn't understand that." |
| 400 | `out_of_range` | a day further ahead than lookups reach | | `daysAhead` | "That day is further ahead than flight times reach." |
| 400 | `not_available` | AeroDataBox's 451 for that flight | | | "That flight can't be looked up." |
| 403 | `not_enabled` | any phone that is not the maintainer's own (Who may ask) | | | "Flight times aren't available for this phone." |
| 429 | `phone_day` | the day's share is used | seconds to 00:00 UTC | `resets` | "You've looked up a lot of flights today." |
| 503 | `unconfigured` | no key, no units, or `ADB_GATEWAY` set to anything but `rapidapi` | 3600 | | "Flight times aren't set up on this relay." |
| 503 | `near_only` | the 80% stop: only flights within about a day and a half | to the cycle's end, at most 3600 | `resumes` | "Flight lookups are limited to today and tomorrow for now." |
| 503 | `quota` | the 70% stop (route search only) or the 92% stop (everything) | the same | `resumes` | "Flight lookups are paused for now." |
| 503 | `too_long` | that airport's board is too long to read | | | "That airport's list is too long to read. Search by flight number." |
| 503 | `busy` | AeroDataBox refused, failed or was slow, or a hold is on | the hold | | "The flight service didn't answer." |

There is no copy to fall back on: a refusal is a refusal, and the phone
keeps showing the times it already has (for at most six days).

### Route search

A route is read from the origin's departures board, keeping the rows bound
for the destination, at most 60. `early` and `late` are the two halves of a
day in the airport's own time; `rest` is "now" at that airport. Every board
call asks for departures with their legs, no codeshares, no cargo, no
private flights, and cancelled flights included. A board longer than 600 KB
is not read, and is refused `too_long`. The board itself is never kept or
handed out: asking for another destination from the same airport is a new
call. A board for an airport alone is not offered.

## Nothing is kept on the relay

Every question is a new call to AeroDataBox. The answer is read, trimmed and
sent to the phone, and then forgotten: it is never written to the database,
to Cloudflare's cache (the call is made with `cacheTtl -1` and
`cache: "no-store"`) or to any other store. The relay's own memory holds,
for at most a minute, only that a phone was refused; never a yes and never
an answer. The
tests hold the relay to this: every database write on the flight path goes
to one of the two counter tables, and no table holds a flight, an airport or
a time.

The two counter tables:

| Table | Holds | Kept |
|---|---|---|
| `flight_usage` | per billing cycle: the units used, calls made, calls refused by the guard, a hold time, and the provider's remaining-units count when it sends one | 13 months |
| `flight_spend` | per UTC day: each share's count under a keyed tag (below) | until the next day |

Neither holds a flight number, an airport, a time, a phone id or a radar
id. The daily cleanup deletes old rows in a batch of its own.

**How often a saved flight is asked about.** Since every ask is a new call
on the free plan, the app keeps the asks few. It asks again only when
something new could come, by this table (`FlightSearch.freshFor`), never more
than 12 times in 24 hours for one flight, and never more often than every
five minutes ("Check again" included). For a flight, `dep` is the revised
(else scheduled) departure and `arr` the arrival:

| When | Asked again after |
|---|---|
| more than 72 h before `dep` | at 72 h before `dep` |
| 24 to 72 h before | 24 h |
| 6 to 24 h before | 6 h |
| 2 to 6 h before | 2 h |
| from 2 h before `dep` to 25 min before it | 1 h |
| from there to `dep` + 20 min | at `dep` + 35 min (15 min to 1 h) |
| in the air, before `dep` + 25 min | at `dep` + 35 min: the airline has a new landing time from the plan being flown |
| in the air on a flight of 4 h or more, 30 min or more before half way | half way |
| otherwise in the air (after `dep` + 20 min, until `arr` - 40 min) | at `arr` - 40 min (at least 30 min): the radar and the network follow it meanwhile |
| from `arr` - 40 min to `arr` + 20 min | 30 min |
| after `arr` + 20 min, or status `arrived` or `cancelled` | never (final) |
| `legs: []` for a day more than 2 days away | 24 h; nearer, 6 h |

Each boundary belongs to the row below it: exactly 72 h before `dep` is 24 h,
exactly 2 h before is 1 h, exactly `dep` + 20 min is in the air. The final
rows are read first, then the arrival's, then the departure's. A flight with
no departure time is asked again after 6 h. For an empty answer the day's
00:00 UTC stands for `dep`. A flight with no copy of its times (none yet, or
the old one deleted at six days) is first asked about 72 h before 00:00 UTC
of its date. When a refresh no longer finds the flight's leg, the old copy is
kept, marked, and the flight waits as an empty answer would. The shared
fixture `tests/fixtures/flight-lookup.json` (`fresh`) holds the table.

With the app open the whole time, one flight comes to about a dozen calls in
all, and at most about ten on its busiest UTC day, so two flights on one day
(a return trip) fit under the relay's least day line (`SHARES.paceFloor`).
About ten flights a month fit the free plan with room for searches.
`tests/test_app_flight_search.py` walks one flight's whole life through the
table and holds it to this.

The relay never asks anything by itself: the app asks again for a saved
flight while it is open.

## The budget

The relay counts every unit before spending it, and stops well before the
plan's limit. Settings, by name only (each relay's maintainer sets their own
numbers in their own `relay/wrangler.toml`, never in git):

| Setting | Default | Meaning |
|---|---|---|
| `ADB_API_KEY` | (a secret) | the key; with none, nothing is looked up |
| `ADB_GATEWAY` | `rapidapi` | only `rapidapi` is accepted; anything else leaves lookups off. AeroDataBox's API.Market listing is for businesses only, and is never used |
| `ADB_MONTHLY_UNITS` | `0` | the free plan's units per billing cycle. `0` looks up nothing |
| `ADB_CYCLE_DAY` | `1` | the day of the month the plan's units start again. If unsure, the later day |
| `ADB_DAYS_AHEAD` | `180` | how far ahead the plan answers |
| `ADB_RATE_PER_S` | `1` | upstream calls a second, the plan's rate |

There is no setting for a paid plan or one that bills past its units: this
relay is for the free plan only, and the credit is always required.

Every upstream call first takes each daily share, then reserves its units for
the cycle, each with one statement that cannot pass its limit; a call never
happens without both. Units are never handed back. When the gateway reports a
higher unit count for a call, or a remaining count that means more was used,
the higher number is taken.

**Stops**, as shares of `ADB_MONTHLY_UNITS`:

| Used | Still causes upstream calls | Refused as |
|---|---|---|
| under 70% | everything | |
| 70% to 80% | everything but route search | `quota` for `route` |
| 80% to 92% | only flights leaving or landing within 36 h, and number search for today and tomorrow | `near_only` |
| 92% or more | nothing | `quota` |

**Pacing:** units in a UTC day may not pass `max(40, 2 × (0.92 × cap - used) /
days left in the cycle)`, so a cycle is not spent in its first days. Past it,
a question that would call is refused 503 `quota` with `resumes` set to the
next UTC day (Retry-After to 00:00 UTC, at most 3600).

**Shares per UTC day:**

| Share | Limit |
|---|---|
| a phone's asks, all kinds but `status` | 150 |
| a phone's searches (asks without `"for": "watch"`) | 40 |
| a phone's upstream units | 120 |

The shares are kept under keyed tags (`HMAC-SHA-256` with a key worked out in
memory from the relay's secret), so the database alone cannot be matched back
to a phone, and they are deleted the next day.

**Upstream failures:** 401 or 403 holds every call for an hour ("key
refused" on `/fleet`); a rate 429 holds for its Retry-After, 5 to 60 s; a 429
that says the quota is used marks the cycle used up; a 5xx, a timeout or JSON
that does not parse holds 120 s; a 400 is passed on as `bad_request` and a
451 as `not_available` (the phone then leaves that flight alone for a day).
The relay waits 5 s for AeroDataBox; the phone waits 12 s for the relay.

**Never a plan that bills past its units.** On the free plan, which stops at
its limit, any error in the relay's count only stops lookups early.

## What is kept and logged

- The relay logs nothing about a person or a flight: its only console lines
  are fixed words.
- The relay keeps nothing AeroDataBox sends, but for the two times in a locked
  list it can't open (rule 4). Its database keeps only the two
  counter tables above: numbers, and day tags keyed by the relay's secret
  (`HMAC-SHA-256` with a key worked out in memory), with no flight, phone id
  or radar id.
- AeroDataBox (and RapidAPI, which carries the question) sees the relay, the
  flight number and the day, or the airports and the day: never the phone,
  its address, its location or its note.
- On the phone the times are kept with the watch in the watch file (not in
  backups) and shown in the list, the search and the flight's page, never on
  the map. Everything from AeroDataBox (the schedule, and a lookup's "nothing
  that day") is deleted six days after the relay's fetch, for every role; with
  the watch; on any unpairing; and when the phone may no longer have flight
  times. The six days are checked when the list is loaded and each time the
  app comes to the front, before anything is shown, so they hold however
  long the app was closed. A watch file the app cannot read is set aside
  without its `schedule` and `lookup` keys, or deleted when they cannot be
  taken out. A watch file written by a newer build is not opened at all by
  an older one; the newer build drops its own copy when it runs. A refresh
  brings a new copy with a new fetch time. See `docs/privacy.md`.
- No bulk lookups, no export, no sharing of the raw answer: the app has no
  way to send a flight's times anywhere but, locked, to the person's own radar
  for alerts with the app closed (two times a flight, see above), and the relay answers only one
  flight, one number's days or one route at a time, for a flight the
  maintainer watches or searches for.

## The credit

"Flight times: AeroDataBox", a link to https://aerodatabox.com, with
"Informational only. Not for navigation or safety." beside it, is shown
wherever its data shows: under search results, on the full-size result card,
on a flight's page, under the airline's news in the list, and at the foot of
the list whenever a row shows the airline's times. About & credits lists
"Flight times and schedules: AeroDataBox" with the same note. The wording
never suggests a partnership or endorsement.

## Tail number and address search (#219)

This part is not AeroDataBox. It asks the public network (FlyItalyADSB,
through the relay), and works on every phone, with or without a paired
radar, and whether or not flight times are on for it. "An aircraft" in the
map's search opens it, and "By its number" under "Add a flight", where a
flight's number goes straight to the form. There one already on the map is followed at once, one
found is shown at once, and a flight's number can be added as a flight; no
airline's times are asked for.

- **What is read.** `FlightSearch.read` takes a US N-number (N12345,
  N123AB: N, a digit 1-9, up to four more, at most two letters and those at
  the end, never I or O), a dashed tail from anywhere ("G-ABCD", "VH-ABC",
  "JA-123A"), a few countries' tails without the dash ("GABCD", only when
  typed in capitals, is no airport and reads as nothing else, so "Dover" is
  never a tail), and six hex digits with a
  digit among them (an aircraft's address, "abc123"). A tail is kept in
  capitals with no dash. Text that reads as a flight and an aircraft
  ("N12345" is also airline N1's flight 2345) offers both, "Flight N1 2345"
  and "Aircraft N12345": the app never picks one for the person. Search,
  Return, "Search again" and a day chip ask for the flight; the aircraft is
  one tap away on its chip. A known airline's code and four digits ("AA
  1234") is that flight only, never also an address. An aircraft has no day:
  the day chips are hidden for a tail or an address, and changing the day
  never asks again for one.
- **What is asked, of whom.** One `GET /v1/net/find?reg=N12345` or
  `?hex=abc123` to the relay for each Search, signed by the phone exactly as
  `GET /v1/net/aircraft` is (any signed phone or radar, paired or not). The
  relay asks FlyItalyADSB for that one aircraft and answers with the same
  slim aircraft the network's aircraft come in, and when its copy was made.
  Only aircraft in the air and seen right now are found. Nothing is asked
  again on its own: a busy relay is said ("The network can't be asked just
  now"), with "Try again".
- **Found.** One row: the registration, the type, the callsign, the
  altitude, how far it is from the person (and from the radar, if one is
  paired), and how old the copy is when over a minute. A tap closes the
  search, puts it on the map wherever it is, follows it and opens its
  details; the follow keeps up with it as any other (#147).
- **Not seen.** "N12345 isn't being seen right now", with "Alert me
  when N12345 is near": an aircraft watch by its tail number (or address). The radar's
  own record gives it its address the first time the radar hears it, and
  puts it to the watch rules then. Its alerts are as any aircraft watch's:
  only when the radar hears it near. Nothing the phone knows of the aircraft
  is used to make it, so the reply is the same for every aircraft (it is
  added to the list). The watch is marked as made from a search
  (`fromSearch`): if its aircraft turns out hidden or private, it is treated
  as never seen. No match, no alert, no mark on the map, and the watch stays
  in the list with nothing said, so it never tells the person that the
  aircraft exists or is near. (A watch made from an aircraft on the map is
  still removed, with its note, as before.)
- **The hidden rule, for the find route.** An aircraft on the FAA's LADD
  list or with a privacy address (`dbFlags & 12`) is never found by
  `/v1/net/find`: the relay answers exactly as for one not seen, cached the
  same way, and the app says the same words. One the phone already knows to
  be hidden is not even asked about. So the find route never confirms that a
  hidden aircraft exists.
- **What the find route does not cover.** The network's area feed,
  `GET /v1/net/aircraft`, still carries hidden aircraft, marked by their
  `dbFlags`, with what the network has of them (their registration too).
  The app draws them on the map like any other aircraft, and their details
  show what the feed says. It never gives them a notable reason, never
  alerts on them, never matches a watch to them, never follows them, and
  flight search never finds them.

## Turning it on (for a relay's maintainer)

Anyone running their own relay needs their own AeroDataBox account and key,
on their own terms with AeroDataBox and RapidAPI. This repository's key is
never shared, and a relay with no key answers `unconfigured`.

1. **Sign up on RapidAPI** (never API.Market) and subscribe to AeroDataBox's
   free plan, which stops at its limit. Read AeroDataBox's and RapidAPI's
   terms on the day you sign up. Non-commercial use only.
2. **Add the counter tables** (once, before deploying):
   `npx wrangler d1 execute <database> --remote --file=migrations/2026-12-19-flight-lookups.sql`
3. **Set the key:** `npx wrangler secret put ADB_API_KEY`, and paste the key
   when asked. It is never in a file.
4. **Set the numbers** under `[vars]` in your own `relay/wrangler.toml`, from
   your plan: `ADB_MONTHLY_UNITS`, `ADB_CYCLE_DAY`, `ADB_RATE_PER_S`, and
   `ADB_DAYS_AHEAD` if your plan's reach differs. A cycle day later than the
   real one only stops lookups a little early; an earlier one could start a
   fresh count while the provider is still counting.
5. **Deploy**, then at `/fleet` mark your own phone "Mine" under "Your
   phones" (it must be paired with one of your radars). Check that the
   section "Flight times (AeroDataBox)" says "Key set: yes. On." and lists
   your phone as getting flight times. Open "Add a flight" on the phone: the
   search field appears. On any other phone, "Add a flight" offers "By its number" and
   "By its route".

**If the key leaks:** set a new one at once (`npx wrangler secret put
ADB_API_KEY` again, after making a new key on RapidAPI), and tell RapidAPI
without delay.

**If you stop:** unsubscribe at RapidAPI, then
`npx wrangler secret delete ADB_API_KEY` and deploy. The relay holds nothing
from AeroDataBox that it can read; each phone and radar deletes what it has
within six days. Turn off alerts with the app closed to take back the locked
list, or it goes within 7 days of its last update.
